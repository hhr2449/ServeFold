# KV affinity, congestion limits and exact parameter search

Use the cluster binary built by `make`. Linux and WSL are supported. All examples start cold. The default dispatcher is unchanged.

~~~bash
./servefold cluster examples/live18/requests.csv --route kv --config examples/live18/pool.json --engine kv-limit --requests --routes --out out/one
./servefold cluster examples/live18/requests.csv --route kv --grid examples/frontier18/grid.json --engine kv-frontier --directory sparse --out out/grid
./servefold cluster examples/live18/requests.csv --route kv --config examples/frontier18/template.json --engine kv-plane --directory sparse --out out/plane
~~~

These examples use the **external** arrival times in the CSV. For a dependency graph use [live simulation](live18.md). A pool can be homogeneous or a list in fixed instance order. Optional `affinity` is a nonnegative integer. At each dispatch compute H, the worker with most visible contiguous full prompt pages, breaking ties by fewer unfinished requests then lower ID. Use H only for a positive hit and at most `affinity` unfinished requests on H. Otherwise take the least unfinished worker, breaking ties by ID. Zero still accepts a hit on an idle worker. Omitting the field gives unbounded affinity. A worker with a shorter hit can be selected on fallback. The reported score is always that of the selected worker. See [cluster](cluster.md) for sample and launch order. A stale sample does not roll back prior assignments.

## Which command to use

* `kv-limit-step` and `kv-limit-scan` compare the whole pool. The step engine disables jumps. The scan engine enables eligible jumps. `kv-limit` uses historical producers and materializes a cold worker only on assignment.
* `kv-frontier` shares results within one grid. It compares the configurations of the used prefix exactly, allowing an arbitrary cold suffix. A row with `reuse_of >= 0` references an executed row by zero-based ordinal. It inherits semantic outputs and pads unused workers with zeros. Physical timing, probe and memory fields remain empty. `kv-suffix` only copies results with unchanged affinity. `kv-branch` requires each branch condition to stay unchanged. Both are comparison engines.
* `kv-plane` takes a **single instance** as template. Leave affinity out. It enumerates all replica counts and all nonnegative integer limits as a disjoint set of regions. Each row represents one dispatch tape, with the scores and latencies on that tape. `kv-plane-branch` uses a more restrictive certificate and can produce many more rows. Use `cluster` for these summary-only runs. To inspect individual decisions, replay a point with `kv-limit`.
* `--directory sparse` uses per-worker open addressing for local cache groups. It can save substantial initialization time and memory with many inactive groups. Dense indexing is faster when a large fraction of the keys are touched. The environment variable SERVEFOLD_SPARSE=1 selects sparse storage for direct native replay. Neither option changes simulated cache capacity.

## Reading an entire plane

For row r let A be `actors_used`. For a desired count m, discard m < A. At m = A use `tight`. For any m > A use `spare`. The two values are inclusive endpoints. A reversed interval is empty and 2147483647 as the upper endpoint covers every larger integer. Exactly one row covers a query. Worker records describe the A active workers. Any remaining instances are idle. Throughput, latencies and total busy time carry over. When computing utilization divide by the requested worker count. Recalculate GPU-hours and resource price for that count.

~~~python
import json
def lookup(path, m, threshold):
    rows = json.load(open(path, encoding="utf8"))["rows"]
    for row in rows:
        a = row["actors_used"]
        if m < a:
            continue
        lo, hi = row["tight" if m == a else "spare"]
        if lo <= min(threshold, 2147483647) <= hi:
            return row
    raise ValueError("uncovered point")
~~~

The certificate applies to a fixed trace, fixed clock, fixed feedback rule and independently operated cold workers. It relies on a nonselected worker being unaffected by a dispatch and on decisions changing the state only through the selected ID. Remote publication, other dispatch side effects, randomized tie breaking, prewarmed workers or a clock that changes with total pool size require a separate proof. A varying hardware model must be run separately. The number of distinct tapes can grow quadratically with request count. A rectangular grid is often cheaper when only a few points are needed. Each executed trajectory needs covered prices when an offline fee table is used.

## Other comparison engines

With the original unlimited KV policy, `kv-index` records possible root producers, `kv-deep` checks deeper segments first, `kv-resident` maintains exact page presence across workers, and `kv-demand` defers global load correction to complete misses. `kv-batch` reuses identical consecutive reads and `kv-level` treats them as a level-order allocation problem. `kv-auto` chooses using the immutable trace prefix and pool size. Its selector codes 1 through 4 mean index, deep, demand and resident. Selection affects runtime only.

For a grid at a fixed worker count use `kv-width` to certify smaller batch widths. `kv-guard` also tests lower token and chunk limits and extra capacity before any eviction. `kv-cover` tracks the latest eviction by segment to certify extra capacity after evictions. A failed admission or preemption disables capacity expansion and grant budget changes for that worker. Each entry in `bounds` holds minimum batch, minimum token budget, minimum chunk and maximum pages. The other endpoints are given by the source cell. An unlimited chunk normalizes to 2147483647. Reuse depends on grid order. The shadow directory may cost more than the work it saves.

## Continuous weights

With `kv-price`, add `"price": [1, 2]` to a pool to value one visible page at half an unfinished request. The dispatch score is price × visible pages minus unfinished requests. Maximize it, using lowest ID on a tie. A price of zero gives least-load routing. Both integers must be in 0..2147483647 and the denominator must be positive. Use `kv-prices` with the single template, omitting price, to enumerate all nonnegative real prices.

~~~bash
./servefold cluster examples/live18/requests.csv --route kv --config examples/frontier18/template.json --engine kv-prices --out out/prices
~~~

Use the same replica-count rule as for the discrete plane. Here each interval is **left closed and right open**. An endpoint is [numerator, denominator, side]. A zero denominator denotes positive infinity. A side of zero denotes the exact ratio and a side of one denotes the cut immediately to its right. Compare ratios exactly, then compare side. A real query at a rational price has side zero. For example, [[1,2,0],[1,2,1]] contains exactly 1/2. Discard reversed and empty intervals. The reported `price` is the symbolic representative used for that simulation, which can include a right limit.

For native grids using AISim, the fee counters cover all executed cells through the current row. Reused cells do not add queries. In an offline run every shape reached anywhere in the sweep must be present. Compressed search is most useful for sensitivity, failure boundaries and joint resource planning. It can do more work than early stopping for a single easy SLO.

## Certify a price range across workload windows

Run a separate `kv-prices` sweep per window. Use the same policy and units. Each input represents an independent cold start. The command accepts one or more complete price surfaces and tests each window's p90 separately. Files are trusted simulator outputs. The command checks partition coverage and interval shape, not data provenance or equivalence of the model settings.

~~~bash
./servefold certify out/prices/surface.csv --ttft-ms 100 --e2e-ms 200 --tolerance 0.05
./servefold certify out/prices/surface.csv --ttft-ms 100 --e2e-ms 200 --tolerance 1/20 --instances 2 --price 1/8
~~~

Tolerance is a fraction in [0,1). Every actual price between (1−tolerance) and (1+tolerance) times the center, including both endpoints, must pass. The command removes the centers exposed to a failing interval from any window. It checks every fleet width up to stabilization, then verifies the unbounded tail. Without a fixed fleet it returns the minimum feasible `instances`, a rational example `price`, and the complete list of feasible center `intervals` at that width. Bounds use the same cut encoding as the sweep. With both options it reports pass or fail and, on failure, the first offending window (one-based), source ordinal (zero-based), actual price and latencies. Symbolic analysis uses arbitrary-precision fractions. Replaying an individual price in the native engine requires the 32-bit limits above.

This command reads the full price tables. Its guarantee covers the given windows and routing score. Variations in hardware time, feedback policy or future arrivals require additional surfaces.
