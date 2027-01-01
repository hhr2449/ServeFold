# Completed cache publication with online KV routing

Use a static pool, built-in KV routing and external arrivals. The default completed-publication method remains the per-step reference. To select a different implementation set `"publication": "completed"` and `"advance23": "span"`. The example uses a two-worker pool and overrides the third request.

```sh
servefold online --config examples/online20/completed23.json --events --override '{"id":2,"instance":1}' --out fresh
```

The output includes requests.csv, decisions.csv, events.csv and run.json. The example has seven requests. With the override the p90 first-token latency is 6920600 ns. Use `run.json` for exact invocation and counters. No change in service time is intended. The optimization concerns simulator CPU time.

|advance23|Cache visibility update|Local decode|
|---|---|---|
|step|All groups on a change|One round|
|delta|Touched groups|One round|
|jump|All groups on a change|Histogram|
|wheel|All groups on a change|Completion wheel|
|span|Touched groups|Histogram|
|ring|Touched groups|Completion wheel|

An actor can have one unpublished launch. Its changes become visible at completion. While the launch is in flight, reads use the state committed before it. At equality a read sees the actual pool, and dispatch precedes the next grant. The log records additions and the disappearance of the last physical copy. A new launch commits the previous log. A dense log switches back to a full refresh. A span must leave the final crossing of an observation boundary separate if the span would hide the eviction of a previously visible page. The completion wheel keeps the final launch on the global event queue to preserve request row order.

These modes have no lifecycle, graph, Python callbacks or link transfer. No forced performance target is assumed. With frequent preemption, the step method can cost less than maintaining a wheel.
