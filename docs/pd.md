# Separate prefill and decode pools

Run from the repository root with a fresh output directory. The two examples exercise heterogeneous workers with a reusable destination cache and two simultaneous transfers from the same source.

~~~bash
make bin/servefold-pd
./servefold pd examples/pd17/trace.csv --config examples/pd17/system.json --out out/pd --requests --events
./servefold pd examples/pd17/parallel.csv --config examples/pd17/parallel.json --out out/parallel --requests --events
python3 tests/pd17.py
~~~

This is a controlled scheduling model with known request lengths, position costs or [AISim forward estimates](fees18.md), and one link. It supports external arrivals, asynchronous handoff, destination backpressure and local prefix sharing. It omits speculative output, cancellation after admission, preemption, offload, pipeline parallelism and topology-dependent transport.

### Eight GPUs with tensor parallelism

~~~bash
./servefold pd examples/shared17/requests.csv --config examples/fees18/pd.json --fees examples/fees18/pd.tsv --fees-mode offline --engine span --requests --events --out out/pd8
~~~

The example has two P and two D workers. Each worker models a TP2 pair. The offline file covers the query shapes of this example. Expect eight completions, six reused pages and sixteen transferred pages. For new inputs, run with an AISim manifest and the default `memo` mode to populate a new table. Record exports with `SERVEFOLD_FEES18_EXPORT=/absolute/path/table.tsv`.

When using `--fees`, omit `launch_ns` and `token_ns`. Each worker supplies either `pages` or `kv_mib_per_gpu`, the integer MiB **remaining** for KV after weights, workspace and reserves. Each 16-token page costs 2 MiB on each GPU, rounded down in page counts. These example pools deliberately limit usable KV to 20 and 24 MiB per GPU to exercise backpressure. The link charges one logical page per transfer, including both shards. With 4 MiB per page, 65,536 ns models an aggregate 64 GB/s. Setup and bandwidth are scenario inputs.

P and D use the same frozen estimator on pure P batches and pure D batches respectively. With `--fees`, the default engine is `step`. The `page` engine provides a literal link reference. `span` requires offline fees and no grant trace. It indexes contiguous rows of the same decode batch size and past-KV remainder modulo batch size. It adds individually rounded durations over known intervals, truncating at a missing coordinate, departure or admission boundary. The heap engine uses a position-cost formula and is unavailable with these fees. In `summary.json`, `gpus` counts physical GPUs across both pools and `fees18` reports queries and the decode index. The native CPU counter excludes the separate estimator process.

## Workload and settings

Use a sorted CSV with positive `input_length` and `output_length`, and either `arrival_ns` or `timestamp` in ms. A positive `stop_after` may shorten the known output. PD retains the input origin. Request IDs are zero-based in row order. A `prefix` field may contain whitespace-separated unsigned 32-bit labels for complete 16-token prompt pages. The label path up to a page determines its identity. The CSV interner retains identities shared by two or more paths and groups consecutive pages with identical users. This is offline identity preparation. A trusted external [KVT1](semantics.md#kvt1) already contains its identity groups. Groups extending beyond the complete prompt pages are skipped. Require prompt plus output length at most 524,288.

See [system.json](../examples/pd17/system.json). All numeric fields are integers.

| Configuration | Meaning |
|---|---|
| `prefill`, `decode` | Each array contains 1–1,024 workers. Indices within a pool start at zero. |
| `pages`, `batch` | Each worker has 1–1,000,000,000 private KV slots and a batch cap of 1–2,048. One slot holds 16 token positions. |
| `launch_ns`, `token_ns` | Each worker pays its launch cost per round and its token cost plus the one-based position in ns for each computed position. Both coefficients are in 0–1,000,000,000. |
| `budget`, `chunk` | Prefill only. The total grant budget lies between batch width and 65,536. The per-request limit lies in 1–65,536. Each active decoder processes one token per round. |
| `route` | `least`, `rr`, `cache` or `fixed`. |
| `reuse` | Boolean enabling committed D prefix reuse. P always computes the entire prompt. |
| `setup_ns`, `page_ns` | Work at full link speed per command and per page. Setup is 0–1,000,000,000 and the page cost is 1–1,000,000,000. |
| `channels` | Optional maximum number of simultaneous commands, 1–16. The default 1 serializes transfers. All channels together share one link. |
| `release` | `page` returns a source slot when that page arrives. `command` holds the remaining source slots until the final page. These are different policies. |

The `least` router minimizes outstanding assignments. P counts until complete handoff or single-output completion. D counts from assignment at the first token through delivery of the final token, including blocked and in-flight jobs. `cache` requires reuse and uses the same P selection. D maximizes the committed matching prefix before applying `least`. Ties favor lower worker indices. `rr` starts at the ordinal modulo pool size and walks cyclically. The P ordinal counts arrivals and the D ordinal counts handoffs in P completion order. All three skip workers unable to hold this request alone.

For a controlled replay set `route` to `fixed` and add `--routes out/pd/requests.csv` with the same input. The file must have columns `id,p,d`, exactly one row per request in any order, and `d=-1` for single-output requests. Neither online feedback nor reassignment changes these placements. The two worker indices cost one pair of integers per request. Every configuration rejects a request without an eligible placement.

## Execution order

1. At a timestamp, retire D rounds in worker order and emit completions in local admission order. Return references before subsequent cache reads.
2. Apply link service since the last timestamp under the old rates. Release all due source pages. In command order publish completed copies at D and enqueue their requests.
3. Retire P batches in worker and active-list order. The last prompt grant delivers the first token. An output of one ends here and releases P immediately. Otherwise choose D and append to its reservation queue.
4. In D order, retry eligible FCFS heads and reserve whole sequences. An accepted request enters the link queue or commits immediately on a complete hit. Fill vacant transfer slots in queue order. The active set now determines the rates until the next change.
5. Route simultaneous arrivals in input order. Start idle P batches, then idle D batches in worker order. A running round is indivisible.

A P worker reserves ceil(prompt/16) pages before its first grant. Senior active requests take grants before new ones, subject to the token budget and chunk limit. A blocked head cannot be bypassed. After prefill its source slots remain occupied until the corresponding releases. A D worker reserves ceil((prompt + output − 1)/16) pages, with shared active hits charged only once. Failure leaves the destination and the original source reservation intact. A completion or cache publication can unblock the head. The D ready queue follows actual commit order. Prefix hits and transfers may overtake earlier reservations.

At reservation, a D hit takes references and returns the matching P slots immediately. Idle cached runs occupy reclaimable D space. They are evicted oldest first as whole runs. Missing runs stay private through transfer, including duplicates already in flight. At commit, a duplicate joins the visible copy and returns the redundant slot allocation. On D completion, the private suffix is freed and runs whose reference count drops to zero enter the idle list from deep to shallow. No partially received copy is readable.

With m active commands each receives 1/m of link speed, including setup work. The clock uses units of 1/lcm(1,…,channels) service ns. Completion is visible at the first integer wall ns reaching the work threshold. A lane finishing its last page discards the fraction of its share beyond that threshold. Earlier pages keep fractional progress. No wall time elapses between simultaneous completions and admissions. Time beyond signed 64-bit ns raises an error.

## Exact execution options

| Engine | Transfer and decode |
|---|---|
| `page` | Individual page events and individual decode rounds. |
| `step` | Compressed transfer and individual decode rounds. |
| `span` (default) | Compressed transfer and closed-form D intervals with a scan of the active batch. |
| `heap` | The same D intervals with absolute completion rounds and a heap in admission tie order. |

A D interval ends at the earliest departure. If an incoming committed request can use a free batch slot, the interval is shortened to the first round boundary at or after reception. The round cost rises by the current width in ns per round. This makes the exact sum quadratic in the length of the interval. A serial link needs only its front command to forecast the next source release that could change admission.

For multiple channels, `--transfer` on step, span or heap selects the tracker independently of D execution. The choices are `page`, `bisect`, `bound` and `phase` (default). The latter three use one service coordinate and a cached threshold per blocked source. Binary search uses a conservative lower endpoint across rate changes. The simple bound waits for the earliest pending page plus floor((deficit − 1)/number of source lanes) page periods. The phase method ranks periodic page completions in service coordinates. A membership change at that source invalidates its threshold. A foreign rate change only alters the wall time to reach it.

In [parallel.csv](../examples/pd17/parallel.csv) request 0 starts its transfer at 2,080 ns. Request 1 joins at 3,256 ns after the first has received 1,176 service ns. To admit request 2, the source needs three releases. Their service positions are 1,100, 2,100 and 2,276. Two lanes need 2 × (2,276 − 1,176) more wall ns, so request 2 starts at **5,456 ns**. The first transfer finishes at 9,104 ns. Waiting until that finish would change the batch.

## Outputs

`run.json` records input digest, configuration, command and native results. `summary.json` holds the native results alone. The p90 latencies are exact nearest ranks of first minus send and finish minus send. `finish_ns` runs from first arrival to last completion and `drain_ns` starts at last arrival. `cpu_s` and `wall_s` time the simulation, including incremental rank updates and requested exports, before the final rank selection. Loading, configuration and process startup are outside these timers.

`--requests` writes `requests.csv` in completion order. Worker columns are `p,d`. The absolute timestamps are send, first P admission, first token, D reservation, transfer start, D receipt, first D grant and final token. Missing D fields use −1. Complete reuse has equal reserve, start and ready times. The last two columns count reused and transmitted pages.

`--events` writes visible decisions in order to `events.txt`. Each line begins with time in ns. The remaining fields follow this table. Intermediate D tokens and internal page checks are outside this log.

| Code | Remaining fields |
|---|---|
| A | request, P |
| G | request, grant, cumulative prompt positions |
| P | worker, batch end |
| T | request, chosen D or −1 |
| R | request, hit pages, predicted transfer start and end. Concurrent transfers use −1 until their times are known. |
| L | request starting a nonempty concurrent transfer |
| C | request committed at D |
| D | request starting decode |
| F | request finished |

`delayed_reservations` counts positive waits between first and reserve. Per-worker peak pages count pinned slots including reservations. `link.busy_ns` counts elapsed nonidle time once even under concurrency. `link.release_updates` counts updates to source accounting. `source_wakes` counts intermediate link-only events. `link.multi_queries` counts forecasts for a blocked source with multiple active transfers. `link.suppressed` counts avoided retries. `link.divisions` counts progress and rank divisions, excluding startup and time conversion. The heap reports comparisons separately from the other D engines' scan visits.

`slots` counts reusable active job records. Their payload, fixed routes, resident input and quantile storage have separate byte counts. Waiting IDs, actor objects, link and cache containers, scratch space, allocator overhead and output buffers are additional. These counters do not sum to process memory.
