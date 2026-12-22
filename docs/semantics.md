# Semantics and formats

## Events and pages

Each logical round drains arrivals through the current time. An idle server jumps to the next event. Ties use request ID. Task-tree completions can release successors and launch another root when a lane becomes available. A lane controls concurrent task trees. Simulation workers are separate OS processes.

A page holds 16 tokens. A request with prompt p and output d processes positions 1 through p + d − 1. The last prompt grant delivers the first token. A caught-up request asks for one decode position per round. Grants consume the remaining round budget in order, subject to the chunk cap (zero removes that independent limit). The batch cap covers running requests, including live requests with no grant. The legacy model allows batches 1–64 and budgets from the batch width through 65,536. A profile caps the budget at 4,096. Each page budget must accommodate the largest single sequence.

FCFS keeps the live order. Decode-first stably places caught-up live requests before the remaining live requests. It does not reorder the waiting list. An epoch changes on a logical round boundary. Simulated time advances once for the committed batch. A jump accounts for the same sequence of logical rounds and respects publication, allocation, arrival, completion and budget boundaries.

Grants debit pages in order. When a live grant cannot fit, unprocessed tail victims release pages and return to the front of the waiting list for recomputation. A preemption round does not refill. New admissions stop at a failed head probe. First admission persists across retries. Newly computed shared full pages can be published during a round. Each lookup uses the earliest resident copy of each matching prefix page, bounded by floor((p + output_so_far − 1)/16). Released pages without references join the free queue. The supplied build places anonymous returns at the tail (TAIL_LRU). Head-first returns in other simulators can change hits, queueing and the recommended configuration.

## Clocks

The synthetic duration in nanoseconds is 5,000,000 plus 40,000 per computed position plus the sum of the one-based positions in the grants. A length-k grant after c positions contributes 40,000k + k(2c+k+1)/2. There is no wall-clock sleep. The request timestamps and individual durations use signed 64-bit nanoseconds. Aggregate token counts use 64-bit integers. The program avoids cumulative nanosecond sums across requests.

`--profile file.bin` selects the historical operator cost model. Its little-endian signed int64 payload contains four coefficients, 4,097 fixed costs, and 64 × 4,096 decode values, in this order. [Profile](../src/profile.hpp) combines a fixed batch cost, prefill intercept, slope and position-pair term (scaled by 1,024), and a decode lookup indexed by width and integer mean context. The fourth coefficient extrapolates beyond context 4,095. The historical sensitivity experiment uses [Frontier H200 dense Llama 2 7B operator data](https://github.com/NetX-lab/Frontier/tree/6bf5e3412b0af26a3df3b78947fc60a70b3db8b2/data/profiling/vllm/v0.10.2/compute/h200/llama2_7b_dense_example). Operator medians do not establish end-to-end device accuracy. The profile and input data are external.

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

Rows are in request-ID order starting at zero. External rows use tree −1, no successors and stable arrival order. Other rows use contiguous zero-based tree IDs, a topological order, same-tree edges, nonnegative delays and a root offset from tree launch. A child becomes ready at the maximum predecessor completion plus the corresponding edge delay. Run IDs refer to contiguous ranges of identical prefix ancestry. Split at branches, partial path endings and model boundaries. The [adapters](../experiments/workload/prepare.py) build these runs. A missing identity never creates cross-request sharing.

## Result contract

`requests_<ordinal>.csv` contains id, send, admit, first, finish, hit, preempt and computed. All time columns use integer ns. Hit counts tokens across all admissions, including reentry. The metric initial_hits counts only first admissions. Use that quantity divided by 16 for full-page hits, and divide it by 16 times the sum of floor(p/16) for the first-admission full-page hit fraction. Computed includes replayed positions. redo_tokens counts positions already computed on a previous lease.

TTFT = first − send, queue = admit − send, E2E = finish − send. For d > 1 the per-request mean time per output token after the first is (finish − first)/(d − 1). Request dumps also enable p90 queue and p90 mean TPOT. The latter uses exact rational comparisons and returns a numerator in ns and denominator. It is absent when every output is a singleton. Inter-token gaps require a different output contract. Quantiles use nearest rank, with one-based position ceil(0.9N).

`surface.csv` carries first and last send, last completion, Finish and Drain, input SHA-256, candidate count and a common experiment ID. Duration limits are truncated to integer ns. Full, copied and unresolved rows are distinguished by status. `metrics.jsonl` includes diagnostics and row digests. `manifest.json` binds inputs, options, build, driver hashes and ordered normalized candidates. `run.json` records the active invocation. elapsed_s starts inside the Python command handler. Use an outer timer for process startup through exit. Native RSS is the maximum per-child high-water mark. Tree RSS samples sum concurrent resident sets at dispatch boundaries and may miss short peaks or include shared pages twice. CPU includes child user and system time. Kernel time excludes construction, scoring and output.
