# Service simulation and configuration search

The `simulate` command runs one cluster or PD deployment. `search --config` evaluates a finite grid with the same request-level metrics. For the existing single-engine search with compact summaries and reuse across cells, use `search TRACE --grid FILE`.

## From a clean checkout

The TP2 command that uses examples/api18/pd.json requires the source tree with its fees18 tables. The internal installer includes the split-pool search example, which uses the position clock.

Run at the repository root in Linux or WSL. Choose a new output directory for each invocation. These examples use the included clocks and need no external packages.

~~~bash
make bin/servefold bin/servefold-cluster bin/servefold-pd
python3 servefold simulate --config examples/api18/cluster.json --trace examples/shared17/requests.csv --out out/service
python3 servefold simulate --config examples/api18/live.json --out out/live
python3 servefold simulate --config examples/api18/pd.json --out out/eight
python3 servefold search --config examples/api18/search.json --out out/candidates
python3 servefold search --config examples/api18/pd-search.json --out out/split
python3 tests/api18.py
~~~

The [replica search](../examples/api18/search.json) crosses two routing policies, three replica counts and two KV capacities. The illustrative thresholds select four replicas with 12 pages each. The [PD search](../examples/api18/pd-search.json) crosses one or two P workers with one or two D workers and excludes the four-worker cell under a three-GPU cap. The optional source fixture `examples/api18/pd.json` runs an eight-GPU scenario using a finite table for the supplied trace.

## Python SDK

Set `PYTHONPATH` to the repository's `python` directory. The SDK and CLI return the same summary. A JSON config file resolves its paths relative to its own directory. Arguments supplied separately and paths in Python dictionaries resolve from the current directory. Explicit trace and output arguments override the corresponding config fields.

~~~python
import servefold

result = servefold.simulate("examples/api18/cluster.json", out="out/sdk")
print(result["metrics"]["p95_e2e_ns"])

config = {
    "kind": "cluster",
    "pool": {"batch": 4, "budget": 256, "pages": 32},
    "route": "kv",
    "engine": "kv-auto",
    "model": "rtx4090",
    "grid": {"pool.instances": [1, 2, 4]},
    "slo": {"ttft_ms": 50, "min_rate": 0.95},
}
study = servefold.search(config, "examples/shared17/requests.csv", "out/sdk-grid")
print(study["decision"], study["best"], study["pareto"])
~~~

## JSON reference

| Field | Contract |
|---|---|
| `kind` | Required. Use `cluster` for one worker or a replica pool, `pd` for disaggregated service. |
| `trace`, `out` | Paths, required unless supplied separately. Use an external CSV or trusted KVT1. Cluster CSV uses a normalized origin. PD retains the original origin. |
| `pool` | Required object or relative path to a [cluster](cluster.md) or [PD](pd.md) pool. Worker definitions may differ. In a PD pool, optional `copies` on a worker repeats it at that list position before simulation. |
| `model` | The default is `"position"`. Cluster also accepts `"stages"`, `"rtx4090"` for the [bundled engine-step fit](device.md), or `{"profile":"path.bin"}` for an integer profile such as the [Frontier conversion](../experiments/profile/frontier.py). Both kinds accept `{"fees":"path.tsv","mode":"offline"}` or a live [AISim manifest](fees18.md) using `memo` or `native`. |
| `engine` | A supported engine for that kind. The existing program defaults and restrictions apply. |
| Cluster options | `route`, `period_ns`, `delay_ns`, `apc` (`"on"` or `"off"`), `admission`, `assignments` (map file), `routes` (boolean export), `interaction` (file for live engines). The [live example](../examples/api18/live.json) uses the dependency graph, tool timeout and transfer controls of `kv-live`. |
| PD options | Set `route` inside the pool. Top-level `transfer` selects the link tracker, `events` is a boolean and `routes` specifies a fixed-routing CSV. |
| `max_gpus` | Optional positive integer limit. The fixed TP2 AISim cell uses two GPUs per logical worker. Position, stages and the single-card profiles use one. |
| `gpu_hour_cost` | Nonnegative per-GPU hourly price in one common unit. Defaults to 1, so the cost equals GPU-hours. |
| `slo` | Optional object specifying per-request and aggregate constraints. |
| `objective` | `gpus` (default), `pages` or `cost`. |
| `cases`, `grid` | Optional search-only selection of candidates. |

### Conditional grids

Each object in `cases` replaces selected top-level simulation fields on the common configuration. A case's own `grid` replaces the common grid. Supply separate cases for combinations such as KV-only engines, PD-only options and matched pricing tables. Keep trace, output directory, GPU bound, objective and SLOs common. Compare candidates with equivalent measurement boundaries.

Within a case, each grid key names a field by its dotted path. List indices start at zero. Use `pool.instances` for a replica count, `pool.instances.0.pages` for one worker in a heterogeneous list, or `pool.prefill.0.copies` and `pool.decode.0.copies` for pool ratios. The Cartesian product follows JSON key and array order with the last axis varying fastest. Ordinals start at zero. Duplicate configurations retain separate ordinals.

GPU counts above the limit receive `gpu_limit`. A replica pool where some worker cannot hold the largest sequence receives `insufficient_pages`. PD checks the maximum P and D capacities against the largest prompt and largest sequence needing D respectively. The engine checks placement restrictions such as fixed routes. Configuration errors, uncovered fee coordinates and failed native runs stop the study. Only a completed study emits a final decision.

## Outputs and interpretation

* `summary.json` reports `decision`, `best`, `pareto`, counts, trace digest and wall time. A single simulation also exposes `metrics`, including when its SLO fails. A feasible minimum is optimal only among the enumerated candidates. Ties break by fewer GPUs, fewer total logical KV pages, then lower ordinal. An infeasible study returns a null best. The Pareto list keeps feasible candidates undominated on GPU count, total pages, total cost, p90 TTFT and p90 E2E, minimizing all five. Equal vectors remain tied.
* `surface.csv` contains one row per ordinal. `000000/config.json` and `000000.pool.json` hold expanded settings. Each simulated cell retains native `run.json`, `requests.csv` and any requested route or event logs alongside `metrics.json`. The top-level `config.json` records the submitted document. Reuse its original base directory when resolving relative paths.
* TTFT spans send to first token. E2E spans send to finish. TPOT is (finish − first)/(output length − 1), excluding singletons. Each latency has p50, p90, p95 and p99 by nearest rank. TPOT uses rational ordering and comparisons. Its `_ns` value is for display and `_numerator_ns` and `_denominator` retain the exact value. A distribution with no TPOT observations has null quantiles.
* `slo.ttft_ms`, `slo.tpot_ms` and `slo.e2e_ms` are inclusive per-request bounds. `slo_rate` is the fraction jointly satisfying every applicable bound. A singleton has no post-first-token requirement. `min_rate` defaults to 1. Aggregate constraints such as `p90_ttft_ms`, `p99_tpot_ms` and `min_tokens_s` apply in addition. A missing required percentile fails the constraint.
* `finish_ns` spans the first actual send to the last completion. `tokens_s` counts output tokens, `requests_s` counts completions. `utilization` divides summed compute busy time by worker count and duration. The PD split reports separate P and D fractions. Throughput and utilization are null at zero duration. Cost charges all provisioned GPUs over this interval, including idle time. `network_pages` counts transfers and `network_bytes` uses the known TP2 page geometry where available. PD hit tokens measure D-side reuse. Cluster hit tokens include later admissions.

This path retains exact per-request data and sorts latency samples per executed trajectory. It shares normalized cluster input by APC setting. Independent runs use separate processes. For a homogeneous integer pool with `engine: kv-frontier`, a matching certificate points to the executed representative in `reuse.json`. Read its `records` path relative to that cell. Request metrics carry over. Provisioning, utilization and cost reflect the requested pool size. See [the interval rules](frontier18.md). Budget for linear working memory in the request count and per-cell output files. Run the existing compact search when its narrower output contract suffices.
