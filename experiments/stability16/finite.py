"""Compressed, exact request tables for the first N jobs of a periodic source."""
import argparse
import json
from typing import NamedTuple
from fractions import Fraction
from orbit import decide


class Series(NamedTuple):
    id: int
    send: int
    admit: int
    first: int
    end: int
    hit: int
    preempt: int
    work: int
    count: int = 1
    stride: int = 1
    dt: int = 0
    drift: int = 0
    copies: int = 1
    outer_stride: int = 0
    outer_dt: int = 0

    def at(self, i, j=0):
        t = i*self.dt+j*self.outer_dt
        return [self.id+i*self.stride+j*self.outer_stride, self.send+t-i*self.drift,
                self.admit+t, self.first+t, self.end+t,
                self.hit, self.preempt, self.work]

    def below(self, field, threshold):
        a = getattr(self, field)-self.send
        step = self.drift
        if step < 0:
            a += step*(self.count-1)
            step = -step
        if a > threshold:
            return 0
        if not step:
            return self.count*self.copies
        return self.copies*min(self.count, (threshold-a)//step+1)


class Ledger:
    def __init__(self, job, n):
        if n < 1:
            raise ValueError("positive request count required")
        self.n = n
        self.period = job['period']
        self.initial = job['burst']
        self.burst = len(self.initial)
        self.arrivals = job['arrivals']
        self.pending = {}
        self.series = []

    def sent(self, i):
        if i < self.burst:
            return 0
        cycle, pos = divmod(i-self.burst, len(self.arrivals))
        return cycle*self.period+self.arrivals[pos][0]

    def length(self,i):
        if i < self.burst:
            return self.initial[i][1]
        return self.arrivals[(i-self.burst)%len(self.arrivals)][2]

    def state(self, live, retry, fresh, now):
        def relative(i):
            admit, first, hits, evictions, work = self.pending[i]
            return (fresh-i, admit-now, None if first is None else first-now,
                    hits, evictions, work)
        return tuple(relative(row[0]) for rows in (live, retry) for row in rows)

    def commit(self, row, now):
        i, _, d, _, outputs = row
        data = self.pending[i]
        if outputs and data[1] is None:
            data[1] = now
        if outputs == d:
            admit, first, hits, evictions, work = self.pending.pop(i)
            self.series.append(Series(i,self.sent(i),admit,first,now,hits,evictions,work))

    def repeat(self, live, retry, served, dt, drift, loops, outer):
        if outer is not None:
            assert drift == 0
            for k in range(outer,len(self.series)):
                row = self.series[k]
                assert row.copies == 1 and (row.count-1)*row.stride < served
                self.series[k] = row._replace(copies=loops+1,outer_stride=served,outer_dt=dt)
        else:
            for k in range(-served,0):
                row = self.series[k]
                assert row.count == 1 and row.id >= self.burst
                self.series[k] = row._replace(count=loops+1,stride=served,dt=dt,drift=drift)
        di, time = loops*served, loops*dt
        self.pending = {i+di:[a+time,None if f is None else f+time,h,v,w]
                        for i,(a,f,h,v,w) in self.pending.items()}
        def shift(rows):
            return [(i+di,*x) for i,*x in rows]
        return shift(live),shift(retry)

    def lookup(self, job_id):
        for row in self.series:
            diff = job_id-row.id
            j, diff = divmod(diff,row.outer_stride) if row.copies>1 else (0,diff)
            index, offset = divmod(diff, row.stride)
            if not offset and 0 <= index < row.count and 0 <= j < row.copies:
                return row.at(index,j)
        raise IndexError(job_id)

    def count_at_most(self, field, ns):
        return sum(row.below(field,ns) for row in self.series)

    def rank90(self, field, high):
        lo = 0
        while lo < high:
            x = (lo+high)//2
            if 10*self.count_at_most(field,x) >= 9*self.n:
                high = x
            else:
                lo = x+1
        return lo

    def tpot90(self):
        values = []
        total = 0
        for row in self.series:
            d = self.length(row.id)
            if d > 1:
                values.append((Fraction(row.end-row.first,d-1),row.count*row.copies))
                total += row.count*row.copies
        rank = (9*total+9)//10
        for ratio, count in sorted(values):
            rank -= count
            if rank <= 0:
                return [ratio.numerator,ratio.denominator]
        return None

    def violations(self, first, end):
        # Both latency constraints have the same signed drift. The
        # passing sets are nested prefixes (or suffixes for negative drift).
        return self.n-sum(min(r.below("first",first),r.below("end",end)) for r in self.series)

    def finish(self, steps, examined, now, preempt, hits):
        assert not self.pending and sum(r.count*r.copies for r in self.series)==self.n
        assert sum(r.copies*r.count*r.preempt for r in self.series)==preempt
        assert sum(r.copies*r.count*r.hit for r in self.series)==hits
        return dict(result='complete', n=self.n, explicit_rows=len(self.series),
                    steps=steps,examined=examined,last_finish_ns=now,
                    p90_ttft=self.rank90('first',now),p90_e2e=self.rank90('end',now),
                    p90_queue=self.rank90('admit',now),hit=hits,preempt=preempt,
                    p90_tpot=self.tpot90(),delivered=sum(r.copies*r.count*self.length(r.id) for r in self.series),
                    computed=sum(r.copies*r.count*r.work for r in self.series))


def replay(job, n):
    book = Ledger(job,n)
    answer = decide(**job,ledger=book)
    return answer, book


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('job',type=argparse.FileType())
    ap.add_argument('n',type=int)
    ap.add_argument('--ids',type=int,nargs='*',default=[])
    ap.add_argument('--slo-ns',type=int,nargs=2,metavar=('TTFT','E2E'))
    ap.add_argument('--series',type=argparse.FileType('w'))
    args=ap.parse_args()
    answer, book = replay(json.load(args.job),args.n)
    if answer['result']=='complete':
        answer.update(rows=[book.lookup(i) for i in args.ids])
        if args.slo_ns:
            answer['violations']=book.violations(*args.slo_ns)
        if args.series:
            for row in book.series:
                print(json.dumps(row._asdict()),file=args.series)
    print(json.dumps(answer))
