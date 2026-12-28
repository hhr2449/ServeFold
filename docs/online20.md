# Write an online router

Run these commands on Linux from a source checkout after `make all`. An offline bundle includes the same `examples` directory. From a new working directory, copy that directory locally and use the installed `bin/servefold` in place of `./servefold`.

```sh
./servefold online --config examples/online20/pool.json --out original --events
./servefold online --config examples/online20/pool.json --out alternate --events --override '{"id":2,"instance":1}'
./servefold online --config examples/online20/pool.json --out limited --policy examples/online20/capped.py
```

Use a fresh output directory. The example has two workers, simultaneous arrivals and two labeled pages. The built-in default picks the least unfinished worker, then the lower worker number. With the single override above, request 2 goes to worker 1 and the **next** request 3 moves to worker 0 as a consequence. Replacing the destination with 0 preserves the original actions. A forced dispatch still records the proposed worker. IDs are zero based.

## Python contract

Save a trusted local file defining `choose(view)`. Return one Python integer in `[0, len(view.workers))`. The caller sends one action before the engine makes the next decision. An invalid action stops the run. No action is silently substituted. The following strategy uses only load and worker ID.

```python
def choose(view):
    return min(view.workers, key=lambda worker: (worker.unfinished, worker.instance)).instance
```

The same function works in the SDK.

```python
import servefold
result = servefold.online("examples/online20/pool.json", policy=choose, out="sdk-run")
print(result["metrics"]["slo_rate"])
```

The frozen view contains `dispatch_id`, `request_id`, `attempt` (0), `send_ns`, `sample_ns`, `prompt` (token count) and a tuple of frozen `workers`. Each worker exposes `instance`, `unfinished` and `visible_prefix_pages`. No future arrivals, generated lengths, actual hits or completion times are passed to the callback. Plugins run as trusted Python code with the caller's operating system permissions. Do not open the workload or use post-run data from a plugin. Only deterministic, self-contained policies support reproducible intervention studies.

- Sampling starts from max(0, send_ns − delay_ns) rounded down to a multiple of period_ns when the period is positive. The load includes local dispatches already made and excludes completions reported through the sample time. Same-time arrivals see earlier assignments. Prefix visibility reflects the sampled state. The actual cumulative hit count in requests.csv is in **tokens**, including re-entry.
- A JSON file uses paths relative to itself. Python dictionaries and explicit overrides on the CLI or in the SDK use the working directory. Use exactly one of `route` (rr, least, kv) and `policy` (a Python file). The default admission checks the current grant. The example explicitly uses `known` admission, where the engine knows output lengths for reservation. The routing plugin still receives only the documented view.
- External arrivals use the native reference engine, page size 16 and one pool. Supported clocks are position, stages, rtx4090 and a JSON object containing a trusted binary profile path under the key profile. Verify the calibration domain before drawing a hardware conclusion. A custom policy cannot be combined with a static map, indexed routing or cross-cell reuse. Existing fast paths remain available through `simulate` and `cluster`.
- `decisions.csv` reports visible state on the **actual** worker just before assignment. Join with `requests.csv` by id. Completion order can differ. Specify `--events` for a sorted dispatch/admit/first/finish timeline. Events require additional memory. A temporal difference locates a divergence. Interpreting its effect requires a controlled rerun.
- `summary.json` is written last. Treat a directory without it as incomplete. TTFT and E2E are relative to each request's send time. Percentiles use nearest rank. Single-token outputs have no TPOT sample.

### See both the chosen and skipped workers

Add `--views` to both runs to save `views.jsonl`. Each line is a JSON array in this order.

```python
request_id, attempt, dispatch_id, send_ns, sample_ns, prompt_tokens, workers = json.loads(line)
```

In the last array the index is the worker number and each pair is **[unfinished requests, visible prefix pages]**. For example `[4,0,4,50000000,50000000,24,[[0,1],[0,0]]]` means both workers have zero pending requests and only worker 0 has a visible page. Join by dispatch ID to decisions.csv and by request ID to requests.csv to check where the work actually happened. This option routes built-in policies through the Python reference callback. It incurs extra time and storage and is unavailable for worker lifecycles. See [the comparison guide](explorer20.md).

## Graph feedback and retries

```sh
./servefold online --config examples/online20/graph.json --events --out graph-base
./servefold online --config examples/online20/graph.json --events --override '{"id":2,"instance":0}' --out graph-alt
./servefold compare graph-base graph-alt --ttft-ms 10 --out graph-diff
```

The interaction path enables kv-live-step for shared arrivals with immediate feedback and position pricing. Fixed owners are incompatible. Dispatch IDs follow the actual order (0, 1, 2, 4, 3, 5 by request ID in this example). Tool retries use tool_attempt, while attempt counts model dispatch retries. A tool retry does not resubmit the model. Graph joins can change later send times. The two reported completion clocks distinguish final model output from graph drain including tools and copies.

The additional interaction.txt.events.csv records graph events. The index treats copy identifiers as copy order numbers. For events at the same time, registration precedes first token and finish, then other graph rows, dispatch in operational order, and admission. The display order supports inspection without asserting causal edges.

## First arrival on the simulation clock

For a static pool and a standard CSV of external requests, `first_send_ns` places the first arrival at a chosen simulation time. Enter an integer in nanoseconds, for example `"first_send_ns": 4000000`. CSV arrivals become `first_send_ns + timestamp - first_timestamp` after converting timestamps to ns. Use simulation time relative to the full replay's start. The default is zero. A KVT input carries its own timestamps. The Azure native converter, interaction graphs and lifecycle profiles have separate clocks.

Use the same origin for a baseline and a forced dispatch. The origin is part of the configuration and determines callback times. With periodic reporting, the first visible state after each completion depends on that origin. In a [multi-window comparison](windows20.md#keep-the-feedback-clock-when-slicing-a-trace), count costs from the first arrival and keep the same origin for every policy in a window.

## A reporting boundary with two requests

From an installed copy of the examples, run the following in a fresh directory.

```sh
./sf/bin/python -I examples/online20/report_clock.py clock
```

The script writes `clock/clock.csv` and five pairs of request and worker logs. Two prompts share one full page and arrive 4 ms apart. Reports are sampled every 10 ms with a delay of 2 ms. The capped policy tolerates one extra unfinished request to get a shared page.

In the static pool, the router sees reservations from worker steps that **started strictly before the sample**. An unfinished step can hold a full page. A request placed there may wait until the step ends to reuse it. A step starting at the sample time itself has yet to reserve its pages in this view. Reported completions at the sample time already reduce the load.

| First arrival (ns) | Second sample (ns) | Worker 0 visible pages | Destination | Actual hit (tokens) | Second TTFT (ms) |
|---:|---:|---:|---:|---:|---:|
| 7,999,999 | 0 | 0 | 1 | 0 | 5.960300 |
| 8,000,000 | 10,000,000 | 1 | 0 | 16 | 7.320489 |
| 9,999,999 | 10,000,000 | 1 | 0 | 16 | 7.320489 |
| 10,000,000 | 10,000,000 | 0 | 1 | 0 | 5.960300 |
| 10,000,001 | 10,000,000 | 0 | 1 | 0 | 5.960300 |

With an 8 ms start, the second request arrives at 12 ms. It waits until 13.960300 ms for admission to worker 0. The wait costs more than the saved computation in this model. Compare `views.jsonl` at dispatch with `requests.csv` at admission and completion. The static pool uses reservation visibility. The dynamic graph, PD transfer paths and real devices have their own publication rules.
