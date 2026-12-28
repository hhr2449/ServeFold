# Independent replica pools

Build with `make`. A pool assigns one immutable external stream to independent synchronous workers with local FCFS queues, time, token and sequence budgets, preemption, return order HEAD, optional APC and separate page pools. All workers use 16-token pages, one admission rule and the same cost function. For offload or P/D transfers use [tier](tier.md) or [pd](pd.md). Those have different ownership and routing contracts.

~~~bash
./servefold cluster examples/shared17/requests.csv --config examples/shared17/pool.json --route kv --period-ns 10000000 --delay-ns 2000000 --requests --out out/affinity
./servefold cluster examples/shared17/requests.csv --grid examples/cluster17/pools.json --route least --engine solo --clock stages --apc off --out out/pools
./servefold cluster examples/shared17/requests.csv --config examples/shared17/pool.json --route map --assignments examples/cluster17/map.txt --requests --out out/map
~~~

Use [CSV lengths and optional shared page labels](prefix.md), the Azure header `TIMESTAMP,ContextTokens,GeneratedTokens` or an external KVT1 file. CSV uses the normalized origin in the resulting file. KVT1 uses stored timestamps. Shifting the origin changes sampling phase. For `--config` specify a JSON object. For `--grid` use a list of objects. Supply `instances` as a count or a list of overrides. Each worker inherits `batch` (64), `budget` (2048), `chunk` (0 means unlimited) and required `pages`. Use 1 to 4096 workers. Every row must fit alone in every pool. Budget must be at least batch. For the [measured clock](device.md) use `--profile`. A configuration sweep reuses the input and has independent state per cell.

## What the router knows

At arrival t the router sees the effects of launches strictly before s, where s is max(0,t−delay) rounded down to a multiple of period. A zero period skips rounding. The CLI parameters `--period-ns` and `--delay-ns` default to zero. Completions count if their launch was visible and their end is at or before s. All assignments through the preceding row are known immediately, even those after s. Inputs with equal timestamps keep row order. Ties prefer smaller zero-based worker ID. These rules also cover a suffix of zero-duration steps.

| Route | Winner |
|---|---|
| rr | Input ID modulo instance count. Default. |
| map | One whitespace-separated worker ID per request. |
| least | Fewest assigned requests without visible delivery. |
| queue | Fewest assigned requests still waiting or preempted at the observation. |
| work | Minimum sum of p+d−1 over requests without visible delivery. Requires known lengths. |
| kv | Longest resident complete prefix through floor((p−1)/16), then least. Requires APC. |

`kv` sees reserved page identities at launch. The next grant on that worker still waits for the current batch to finish. No page or generated token moves between replicas.

## Engine choice

| Engine | Use |
|---|---|
| scan | Default local advancement to observations. Static RR reads constant-stride subsequences. |
| reference, step | Detailed ordered merge or per-worker steps. They share local scheduling code. |
| heap, simple, dense, local | Ordered jumps, conservative observation cuts, plain waiting IDs or restricted jumps for comparison. |
| wheel, calendar, adaptive | Explicit decoder completion strategies. Start with wheel for very wide continuous batches. |
| prefix | Inspect workers in tie order until the global lower bound is met. |
| kv-index | KV only. Check possible holders of the first shared run before comparing loads across the pool. |
| kv-batch | KV only. Share one candidate set across consecutive equivalent lookups at a single sample. |
| index | A changing score tree for least, work or queue. |
| horizon | For least or work with position, stages or a certified positive profile. Postpone score reads until a delivery can occur. |
| append | stages, private identities, grant or known, rr/map/least/work. Each worker must have chunk at least budget or unlimited, and enough pages for min(N,batch) copies of the longest row. |
| solo | Least or work with position or stages with APC off. Close isolated requests directly. On contention restore the unresolved tails and switch once to horizon. |

`solo` is useful for many lightly loaded workers. `horizon` is useful for frequent feedback, long generations and many workers. For a profile, horizon verifies strictly positive token fees and nonnegative corrections, then uses the minimum token fee as a lower bound. The bundled 4090 profile qualifies. Other profiles may require scan or index. Solo always requires position or stages. Data-dependent benchmarks are preferable to choosing by replica count alone.

For a fixed stages model with enough pages, try `--clock stages --engine append`. This method projects completion times directly and only updates the final prefill launch and affected decoders. It supports private APC because its page certificate excludes preemption. Active ticket counts stay below the sum of batch capacities. If the backlog is long or feedback slow, irrevocable completions can still require a linear number of timestamp groups. `receipt_peaks` sums group maxima, `calendar_bytes` includes their encoded interiors, and `decoder_shifts` counts how many deadlines the common offset shifts logically. One scalar increment per mixed block updates the whole heap. Each ticket is inserted and removed once. Low counts of ordinary step visits do not measure this different work.

## Experimental KV routing

For the 0.5 opt-in engines see [parameter search and directory choices](frontier18.md), [live copies and tools](live18.md) and [external forward costs](fees18.md).

The two examples below use the existing visibility rules and start with empty independent caches. Rebuild the cluster binary before use. The following examples use separate output directories.

~~~bash
./servefold cluster examples/shared17/requests.csv --config examples/shared17/pool.json --route kv --period-ns 100000000 --engine kv-index --routes --requests --out out/kv-index
./servefold cluster examples/shared17/requests.csv --config examples/shared17/pool.json --route kv --period-ns 100000000 --engine kv-batch --routes --requests --out out/kv-batch
~~~

**kv-index.** A local cache can only get a page from an earlier assignment to that worker. A positive match requires the first shared run. Each root run gets a bit per worker on its first assignment. Even a producer whose prompt cannot reuse a full page is recorded. Eviction leaves the bit set. A set bit always requires a real residency lookup after advancing to the sample. Workers outside this set cannot beat any positive match. If no match survives, choose the least unfinished worker across the whole pool, breaking ties by ID. A full match with zero unfinished requests ends the ascending scan early.

For G path groups, R distinct assigned roots and M workers the index holds G integers and R × ceil(M/64) 64-bit words before allocation slack. A common root can make the filter ineffective. A cold or evicted prefix can require both a candidate scan and a load scan. Remote placement and prewarmed caches would require registering the extra holders before the first visible read.

**kv-batch.** The sample and the path clipped at floor((prompt−1)/16) must both agree. The router compares the actual run IDs and clipped endpoints. At a fixed sample, new assignments are known immediately but cannot launch before the sample. Hence the longest matching set stays fixed. A heap over (unfinished count, worker ID) applies one increment after each assignment. A single row uses ordinary selection. Any new observation, different visible path or future extension with immediate key writes requires a fresh lookup.

**Diagnostics.** With one KV cell, `--routes` writes `routes.csv` in dispatch order. For live graphs this can differ from input order. `send_ns` and `sample_ns` use the input time origin. `instance`, `visible_prefix_pages` and `unfinished_before` describe the winner immediately before assignment. Join by `id` with `--requests` output. The routing score counts visible pages at dispatch. The request's `hit` counts tokens actually reused across admissions, including retries. A disagreement between those quantities can be legitimate.

`kv_candidates` counts bitmap candidates actually probed and `kv_fallbacks` counts decisions that needed the zero-match load rule. `kv_batches` counts multi-row groups and `kv_reused` counts their rows after the first, including empty visible paths. Neither measures cache hits. `kv_index_bytes` and `kv_batch_bytes` are included in request index capacity. With `--profile`, `run.json` also records the profile file's SHA-256. The choice of engine conveys no performance guarantee.

## Results

`surface.csv` lists one cell per row. `run.json` adds worker totals, arguments, input and engine hashes. `--requests` on a single cell emits `requests.csv`. Compare by ID. Row order across replicas has no timing meaning. Global p90 uses nearest rank over all requests. `finish_ns` is the latest completion, `drain_ns` subtracts the final send, and `busy_ns` sums occupied time across workers and can exceed elapsed time. `steps` counts logical local rounds. `solo_done` counts sealed outcomes, which can have nonconsecutive IDs. `handoff` marks a fallback. `actor_reads` counts advancement calls including drain, `boundaries` counts internal observation passes. A handoff can process the same sample twice. `routing_comparisons`, `wake_comparisons` and `wake_visits` separate score selection, updating the delivery tree and scanning remaining output counts.

`waiting_peaks` sums individual high-water counts of explicit waiting IDs and retries at insertion. The implicit RR input does not contribute queued IDs. `tape_bytes` measures coded or dense payload only. Dynamic capacity omits immutable input, ranks, engine objects and allocator slack. Compare these columns and process memory separately. See [scope](known_limits.md).
