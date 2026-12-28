# Semantics and formats

## Events and pages

Each logical round drains arrivals through the current time. An idle server jumps to the next event. Ties use request ID. Task-tree completions can release successors and launch another root when a lane becomes available. A lane controls concurrent task trees. Simulation workers are separate OS processes.

A page holds P tokens. The supported values are 8, 16 (default), 32 and 64. A request with prompt p and output d processes positions 1 through p + d − 1. The last prompt grant delivers the first token. A caught-up request asks for one decode position per round. Grants consume the remaining round budget in order, subject to the chunk cap (zero removes that independent limit). The batch cap covers running requests, including live requests with no grant. The exact and detailed engines allow batches 1–2,048 and budgets from the batch width through 65,536. A profile caps the budget at 4,096 and width at 64. Legacy fast paths support width through 64. Each page budget must accommodate the largest single sequence.

FCFS keeps the live order. Decode-first stably places caught-up live requests before the remaining live requests. It does not reorder the waiting list. An epoch changes on a logical round boundary. Simulated time advances once for the committed batch. A jump accounts for the same sequence of logical rounds and respects publication, allocation, arrival, completion and budget boundaries.

Grants debit pages in order. When a live grant cannot fit, unprocessed tail victims release pages and return to the front of the waiting list for recomputation. A preemption round does not refill. New admissions stop at a failed head probe. First admission persists across retries. Newly computed shared full pages can be published during a round. Each lookup uses the earliest resident copy of each matching prefix page, bounded by floor((p + output_so_far − 1)/P). Released pages without references join the free queue. The supplied build places anonymous returns at the tail (TAIL_LRU). Head-first returns in other simulators can change hits, queueing and the recommended configuration.

A running request owns physical references to the pages it adopted or produced. Publishing a full page can append a second copy of an existing key. The first resident copy remains visible, even if an active reference exists to a later one. A hit on a free copy removes it from the free queue. An active hit costs no free slot. Unreferenced whole pages are returned from deep to shallow. Partial or uncached returns go to the front under HEAD and to the back under TAIL, before the request's cached pages. With APC off, no full pages are reused.

For a waiting head with h matching pages, u of them pinned, and F free slots, the next grant k is limited by remaining budget, chunk and the gap to p + outputs. Grant admission requires h + ceil(k/P) − u ≤ F. Known admission replaces the first two terms with ceil((p + outputs)/P). It never reserves space for unsampled future outputs. Atomic prefill defers a head whose full gap exceeds the remaining budget. Its static budget must admit a complete recomputation for every request and chunk must be zero.

## Stops and cancellations

An optional positive `stop_after` column caps target output before replay. Blank means the original output. `run --cancel events.csv` expects a header `id,cancel_ns`. IDs are zero-based after skipped rows. Time is on the simulation timeline, relative to the first retained arrival for CSV, or as stored for KVT. Use one event per specified request, at or after arrival. Events take effect at the first boundary at or beyond their time. Already committed work stands. Completion wins a tie. A live cancellation releases its references, a waiting cancellation removes the queue entry. External rows only.

The additional request columns are `generated,cancel_ns`. A canceled request keeps its work and timestamps reached so far. Missing events, including its finish, use −1. Quantiles and delivered tokens count completed requests. When none complete the latency quantiles and last completion are −1. All sends count toward the measurement interval, which ends at the final terminal event. Requests/s counts completions, tokens/s counts generated tokens, including partial work. Rates are omitted at zero duration. A partial output surface cannot certify an SLO decision.

## Clocks

The synthetic duration in nanoseconds is 5,000,000 plus 40,000 per computed position plus the sum of the one-based positions in the grants. A length-k grant after c positions contributes 40,000k + k(2c+k+1)/2. There is no wall-clock sleep. The request timestamps and individual durations use signed 64-bit nanoseconds. Aggregate token counts use 64-bit integers. The program avoids cumulative nanosecond sums across requests.

`--profile file.bin` selects the historical operator cost model. Its little-endian signed int64 payload contains four coefficients, 4,097 fixed costs, and 64 × 4,096 decode values, in this order. [Profile](../src/profile.hpp) combines a fixed batch cost, prefill intercept, slope and position-pair term (scaled by 1,024), and a decode lookup indexed by width and integer mean context. The fourth coefficient extrapolates beyond context 4,095. The historical sensitivity experiment uses [Frontier H200 dense Llama 2 7B operator data](https://github.com/NetX-lab/Frontier/tree/6bf5e3412b0af26a3df3b78947fc60a70b3db8b2/data/profiling/vllm/v0.10.2/compute/h200/llama2_7b_dense_example). Operator medians do not establish end-to-end device accuracy. The profile and input data are external.

The alternative `--clock stages` charges 5,000,000 ns if any grant starts before the end of its prompt and another 5,000,000 ns if any grant with prior output reaches p + outputs. A recomputation can activate both flags or neither. The latter case can advance positions with zero elapsed time. The stage rule is independent of the choice of admission and page return order.

## KVT1

All fields are little-endian and signed 32-bit except the four magic bytes and signed 64-bit times. Use trusted adapter outputs. The layout is

~~~text
"KVT1" apc distinct_page_count run_count
run_width[run_count]
request_count
repeat request_count times
    time_ns:i64 prompt output tree successor_count
    repeat successor_count times
        successor_id delay_ns:i64
    path_count run_id[path_count]
~~~

Shared IDs are bound to the granularity indicated by the magic bytes. KVT1 means 16 tokens. KV08, KV32 and KV64 use the same layout. An identity-free KVT1 can be replayed at any supported size. To prepare shared input from your own page labels use the matching binary, for example `bin/servefold-p8 --pack rows.txt input.kvt 1`. Each external line is `-1 time_ns prompt output 0 count label0 ...`. Supply at most floor((prompt + output − 1)/P) known full-page labels per row. Labels describe actual equal pages within their common parent prefix. Never split a 16-token hash into two synthetic 8-token hits.

Rows are in request-ID order starting at zero. External rows use tree −1, no successors and stable arrival order. Other rows use contiguous zero-based tree IDs, a topological order, same-tree edges, nonnegative delays and a root offset from tree launch. A child becomes ready at the maximum predecessor completion plus the corresponding edge delay. Run IDs refer to contiguous ranges of identical prefix ancestry. Split at branches, partial path endings and model boundaries. The [adapters](../experiments/workload/prepare.py) build these runs. A missing identity never creates cross-request sharing.

## Result contract

`requests_<ordinal>.csv` contains id, send, admit, first, finish, hit, preempt and computed. All time columns use integer ns. Hit counts tokens across all admissions, including reentry. The metric initial_hits counts only first admissions. Use that quantity divided by P for full-page hits, and divide it by P times the sum of floor(p/P) for the first-admission full-page hit fraction. Computed includes replayed positions. `redo_tokens` counts computations that restore previous progress on this request. A lease entering at token h and ending at c adds max(0, min(c, previous high-water mark) − h). If a shared page was originally a hit and was later lost, recomputing it counts even if this ID never executed that page before. Thus one repeated position plus one such 16-token page gives 17.

TTFT = first − send, queue = admit − send, E2E = finish − send. For d > 1 the per-request mean time per output token after the first is (finish − first)/(d − 1). Request dumps also enable p90 queue and p90 mean TPOT. The latter uses exact rational comparisons and returns a numerator in ns and denominator. It is absent when every output is a singleton. Inter-token gaps require a different output contract. Quantiles use nearest rank, with one-based position ceil(0.9N).

`surface.csv` carries first and last send, last completion, Finish and Drain, input SHA-256, candidate count and a common experiment ID. Duration limits are truncated to integer ns. Full, copied and unresolved rows are distinguished by status. `metrics.jsonl` includes diagnostics and row digests. `manifest.json` binds inputs, options, build, driver hashes and ordered normalized candidates. `run.json` records the active invocation. elapsed_s starts inside the Python command handler. Use an outer timer for process startup through exit. Native RSS is the maximum per-child high-water mark. Tree RSS samples sum concurrent resident sets at dispatch boundaries and may miss short peaks or include shared pages twice. CPU includes child user and system time. The run_s timer begins after initial construction and ends before the final result collection. In stream and adaptive modes it includes block reads, online rank updates, buffered row production and intermediate writes. Rank replay also includes rebuilding the engine for additional passes. In one-pass mode the final selection and flush fall under metrics_s. Rank replay resolves both ranks during refinement inside run_s. Full-history engines collect quantiles and write request files after run_s.

## Feedback and admission

At each round boundary, count arrivals through the current timestamp that have not completed, including returning and active requests. Blocked admission is reconsidered when grant parameters change. Choose at most one epoch or feedback control. Feedback excludes atomic prefill.

* `--fair-chunk F` requires chunk 0. A single customer can use the whole budget Q. For n > 1 set the individual cap to max(F, floor(Q/n)). New arrivals can affect the grants even at full width.
* `--surge T,Q1,K1` selects budget Q1 and cap K1 when n ≥ T and restores the base parameters below T. Choose Q1 at least as large as the batch limit. K1 of zero removes the individual cap.
* `--admission align` and `slack` require fixed FCFS, external input and no cancellation or atomic prefill. Both start with the known-length check and add headroom for running predecessors. With c the predecessor position after this grant and w its prompt plus outputs before sampling, align adds ceil((w + 1[c=w])/P) − ceil(c/P) pages. Slack adds ceil(w/P) − ceil(c/P) + 1. These checks delay admission without reserving actual addresses. They change grants and latency. Neither guarantees long-run stability or monotonicity in capacity.

Profile forecasts use wider intermediate sums for table prefixes, position pairs and extrapolated decode costs. A hypothetical future window may exceed the representable clock. Comparisons keep the wide value. An absent event uses a separate sentinel so that a real arrival at INT64_MAX remains visible. All committed timestamps must still fit. Provide nonnegative round charges including the extrapolated tail. Zero charges are supported. An arrival at the start of a cost plateau is visible before the following round.

## Conditional flows

Pass a topologically ordered JSON array to `flow`. Each task has positive integer input_length and output_length and may supply stop_after, release_ns, prefix (one unsigned ID per complete prompt page), tenant, priority, age_ns, boost, failed, slo_ns and after. The release is a lower bound in absolute ns. A scheduled failure consumes work. A task is late when completion minus actual send exceeds slo_ns. A tenant is a reporting group sharing the same pool.

Each after edge names a smaller zero-based id, an optional nonnegative delay_ns and a when value among done, ok, fail, on_time and late. The default is done. A skipped task produces no positive signal. All dependencies must resolve before a decision. The default join all needs every edge to match. Join any needs at least one match and still waits for every parent to resolve. The send time is the latest of release_ns, the last parent resolution and the completion plus delay of each matching edge. A skipped branch propagates its absence.

With `--priority`, order the waiting queue by ascending (priority minus earned boost, send, id). Earn the boost once age reaches age_ns. A returning request keeps its original send time. `--decode-first` applies separately to running requests. Task templates, lengths and forced failures are fixed at input time. The realized calls and delays depend on the observed signals. Flow supports exact, physical and reference, the position and stages clocks, grant and known admission, and the two population responses. Flow retains task state and edges. The output tasks.csv includes status, tenant and late. A skipped task has a negative send and no service. The --events option also emits the round trace.
