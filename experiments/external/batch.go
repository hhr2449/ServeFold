// A deterministic closed-loop client of the unmodified BLIS vLLM scheduler.
// Build via build.sh in the pinned inference-sim module.
package main

import (
	"bufio"
	"container/heap"
	"encoding/json"
	"fmt"
	"os"
	"runtime"
	"strconv"
	"strings"
	"syscall"
	"time"

	"github.com/inference-sim/inference-sim/engines/vllm/core/sched"
)

const block = 16
const maxLen = 262144

func check(err error) {
	if err != nil {
		panic(err)
	}
}

func number(s string) int {
	n, err := strconv.Atoi(s)
	check(err)
	return n
}

type event struct {
	id int
	at int64
}

type request struct {
	tree, p, d int
	release    int64
	preds      []event
	pages      []uint32
}

// One marker per 16-token page, chained by BLIS's regular hash. Mixing
// prompt and sampled positions on the same page must preserve the marker.
func (r *request) token(id, pos int) int64 {
	if pos%block != 0 {
		return 0
	}
	j := pos / block
	if j < len(r.pages) {
		return int64(r.pages[j]) + 1
	}
	if j == len(r.pages) {
		return -int64(id + 1) // the first unlabelled page starts a private chain
	}
	return 0
}

func (r *request) prompt(id int) []int64 {
	t := make([]int64, r.p)
	for pos := 0; pos < r.p && pos <= block*len(r.pages); pos += block {
		t[pos] = r.token(id, pos)
	}
	return t
}

func read(path string, capacity int) []request {
	f, err := os.Open(path)
	check(err)
	defer f.Close()
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 64<<10), 1<<20)
	var rows []request
	for sc.Scan() {
		fields := strings.Fields(sc.Text())
		next := func() int {
			x := number(fields[0])
			fields = fields[1:]
			return x
		}
		r := request{tree: next(), release: int64(next()), p: next(), d: next()}
		if r.p <= 0 || r.d <= 0 || r.p+r.d > maxLen || r.p+r.d-1 > block*capacity {
			panic(fmt.Sprintf("id %d: p=%d d=%d exceeds model or pool limits", len(rows), r.p, r.d))
		}
		r.preds = make([]event, next())
		for i := range r.preds {
			r.preds[i] = event{next(), int64(next())}
		}
		r.pages = make([]uint32, next())
		if len(fields) != len(r.pages) {
			panic(fmt.Sprintf("id %d: page count does not match", len(rows)))
		}
		for j, s := range fields {
			n, err := strconv.ParseUint(s, 10, 32)
			check(err)
			r.pages[j] = uint32(n)
		}
		rows = append(rows, r)
	}
	check(sc.Err())
	return rows
}

type queue []event

func (q queue) Len() int { return len(q) }
func (q queue) Less(i, j int) bool {
	return q[i].at < q[j].at || q[i].at == q[j].at && q[i].id < q[j].id
}
func (q queue) Swap(i, j int) { q[i], q[j] = q[j], q[i] }
func (q *queue) Push(x any)   { *q = append(*q, x.(event)) }
func (q *queue) Pop() any {
	n := len(*q) - 1
	x := (*q)[n]
	*q = (*q)[:n]
	return x
}

type result struct {
	send, admit, first, finish int64
	hit, preempt, computed     int
}

type tree struct {
	roots []int
	left  int
}
type client struct {
	rows    []request
	results []result
	succ    [][]event
	need    []int
	trees   []tree
	next    int
	pending queue
}

func prepare(rows []request, lanes int) *client {
	n := len(rows)
	c := &client{rows: rows, results: make([]result, n), succ: make([][]event, n), need: make([]int, n)}
	for id, r := range rows {
		c.results[id].admit = -1
		if r.tree == -1 {
			c.pending = append(c.pending, event{id, r.release})
			continue
		}
		for len(c.trees) <= r.tree {
			c.trees = append(c.trees, tree{})
		}
		t := &c.trees[r.tree]
		t.left++
		c.need[id] = len(r.preds)
		if c.need[id] == 0 {
			t.roots = append(t.roots, id)
		}
		for _, p := range r.preds {
			c.succ[p.id] = append(c.succ[p.id], event{id, p.at})
		}
	}
	heap.Init(&c.pending)
	for i := 0; i < min(lanes, len(c.trees)); i++ {
		c.launch(0)
	}
	return c
}

func (c *client) launch(now int64) {
	for _, id := range c.trees[c.next].roots {
		heap.Push(&c.pending, event{id, now + c.rows[id].release})
	}
	c.next++
}

func (c *client) complete(f sched.Finished, now int64) {
	id := number(f.ID)
	r := &c.rows[id]
	if f.Output != r.d {
		panic(fmt.Sprintf("id %d: generated %d of %d tokens", id, f.Output, r.d))
	}
	c.results[id].finish = now
	for _, edge := range c.succ[id] {
		x := &c.results[edge.id]
		x.send = max(x.send, now+edge.at)
		c.need[edge.id]--
		if c.need[edge.id] == 0 {
			heap.Push(&c.pending, event{edge.id, x.send})
		}
	}
	if r.tree != -1 {
		t := &c.trees[r.tree]
		t.left--
		if t.left == 0 && c.next < len(c.trees) {
			c.launch(now)
		}
	}
}

type metrics struct {
	steps, admissions, hit, preempt, computed    int
	now                                          int64
	client, prompt, add, schedule, clock, update time.Duration
}

// Non-overlapping elapsed durations. Clock includes sampling and accounting.
func lap(start *time.Time) time.Duration {
	t := time.Now()
	d := t.Sub(*start)
	*start = t
	return d
}

func execute(c *client, s *sched.Scheduler, bs int, dump *bufio.Writer) metrics {
	m := metrics{}
	sampled := make([][]int64, bs)
	tokens := make([]int64, bs)
	first := make([]int, 0, bs)
	t := time.Now()
	for len(c.pending) > 0 || s.HasUnfinished() {
		if !s.HasUnfinished() {
			m.now = max(m.now, c.pending[0].at)
		}
		for len(c.pending) > 0 && c.pending[0].at <= m.now {
			e := heap.Pop(&c.pending).(event)
			r := &c.rows[e.id]
			c.results[e.id].send = e.at
			m.client += lap(&t)
			prompt := r.prompt(e.id)
			m.prompt += lap(&t)
			check(s.Add(&sched.Request{ID: strconv.Itoa(e.id), Prompt: prompt, MaxTokens: r.d,
				EOS: -1 << 63, ArrivalTime: float64(e.at) * 1e-9}))
			m.add += lap(&t)
		}
		m.client += lap(&t)
		o := s.Schedule()
		m.schedule += lap(&t)
		if len(o.Order) == 0 {
			panic("BLIS scheduled no work")
		}
		m.steps++
		if dump != nil {
			fmt.Fprintf(dump, "S %d %d %d", m.steps, m.now, s.KV.Pool.NumFree())
			for _, id := range o.Preempted {
				fmt.Fprintf(dump, " -%s", id)
			}
		}
		for _, id := range o.Preempted {
			c.results[number(id)].preempt++
		}
		for _, id := range o.NewIDs {
			x := &c.results[number(id)]
			if x.admit < 0 {
				x.admit = m.now
			}
			x.hit += o.PrefixHit[id]
		}
		m.admissions += len(o.NewIDs)
		dt := int64(5000000)
		first = first[:0]
		for j, id := range o.Order {
			k := number(id)
			r := o.Reqs[j]
			a, b := o.Scheduled[id], r.NumComputed
			dt += int64(40000*a + a*(2*b-a+1)/2)
			c.results[k].computed += a
			if dump != nil {
				h, ok := o.PrefixHit[id]
				if !ok {
					h = -1
				}
				fmt.Fprintf(dump, " %s,%d,%d,%d", id, a, b, h)
			}
			sampled[j] = nil
			if b == r.NumTokens() {
				tokens[j] = c.rows[k].token(k, b)
				sampled[j] = tokens[j : j+1]
				if len(r.Output) == 0 {
					first = append(first, k)
				}
			}
		}
		m.now += dt
		for _, id := range first {
			c.results[id].first = m.now
		}
		m.clock += lap(&t)
		finished := s.UpdateOrdered(o, sampled[:len(o.Order)], sched.TransferOutcome{})
		m.update += lap(&t)
		if dump != nil {
			fmt.Fprintf(dump, " F %d %d\n", s.KV.Pool.NumFree(), m.now)
		}
		for _, f := range finished {
			c.complete(f, m.now)
		}
	}
	m.client += lap(&t)
	return m
}

func writeCSV(path string, results []result) {
	f, err := os.Create(path)
	check(err)
	w := bufio.NewWriterSize(f, 1<<16)
	fmt.Fprintln(w, "id,send,admit,first,finish,hit,preempt,computed")
	for id, r := range results {
		fmt.Fprintf(w, "%d,%d,%d,%d,%d,%d,%d,%d\n", id, r.send, r.admit, r.first, r.finish, r.hit, r.preempt, r.computed)
	}
	check(w.Flush())
	check(f.Close())
}

func main() {
	runtime.GOMAXPROCS(1)
	if len(os.Args) != 8 && len(os.Args) != 9 {
		panic("usage: blis INPUT PAGES MAX_SEQS BUDGET APC LANES OUTPUT.csv [STEPS.txt]")
	}
	a := os.Args
	bs, budget, apc := number(a[3]), number(a[4]), number(a[5])
	t := time.Now()
	caps := strings.Split(a[2], ",")
	rows := read(a[1], number(caps[0]))
	parse := lap(&t)
	for _, ls := range strings.Split(a[6], ",") {
		for _, ps := range caps {
			pages, lanes := number(ps), number(ls)
			if pages < number(caps[0]) {
				panic("smallest capacity must be first")
			}
			t = time.Now()
			c := prepare(rows, lanes)
			prep := lap(&t)
			s, err := sched.New(sched.Config{Policy: sched.FCFS, MaxNumSeqs: bs, MaxNumBatchedTokens: budget,
				EnableChunkedPrefill: true, MaxModelLen: maxLen, BlockSize: block, NumBlocks: pages + 1,
				EnablePrefixCaching: apc != 0, ReserveFullSequence: false})
			check(err)
			var dump *bufio.Writer
			var df *os.File
			if len(a) == 9 {
				df, err = os.Create(a[8])
				check(err)
				dump = bufio.NewWriterSize(df, 1<<20)
			}
			initTime := lap(&t)
			m := execute(c, s, bs, dump)
			run := lap(&t)
			for i, r := range c.results {
				if r.admit < 0 || r.finish == 0 {
					panic(fmt.Sprintf("missing completion for id %d", i))
				}
				m.hit += r.hit
				m.preempt += r.preempt
				m.computed += r.computed
			}
			metricsTime := lap(&t)
			if dump != nil {
				check(dump.Flush())
				check(df.Close())
			}
			writeCSV(a[7]+"."+ls+"."+ps+".go.csv", c.results)
			output := lap(&t)
			var usage syscall.Rusage
			check(syscall.Getrusage(syscall.RUSAGE_SELF, &usage))
			check(json.NewEncoder(os.Stdout).Encode(map[string]any{
				"lanes": lanes, "pages": pages ,
				"n": len(rows), "steps": m.steps, "admissions": m.admissions, "hit": m.hit, "preempt": m.preempt,
				"computed": m.computed, "virtual_ns": m.now, "parse_s": parse.Seconds(), "prep_s": prep.Seconds(),
				"init_s": initTime.Seconds(), "run_s": run.Seconds(), "metrics_s": metricsTime.Seconds(), "output_s": output.Seconds(),
				"client_s": m.client.Seconds(), "prompt_s": m.prompt.Seconds(), "add_s": m.add.Seconds(),
				"schedule_s": m.schedule.Seconds(), "clock_s": m.clock.Seconds(), "update_s": m.update.Seconds(),
				"rss_kib": usage.Maxrss, "cpu_s": float64(usage.Utime.Nano()+usage.Stime.Nano()) * 1e-9,
			}))
			parse = 0
		}
	}
}
