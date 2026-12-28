# Does copying a prefix help when routing stays fixed?

The four-arm study uses the [Mooncake conversation trace](https://github.com/kvcache-ai/Mooncake/blob/main/FAST25-release/README.md). Obtain `conversation_trace.jsonl` separately under its source terms. The script requires SHA-256 `b8cbb061a85206d729d91cdc2981f43c9e0d99209dce588d3af5f7934408b9df`. No model weights are required. The examples are local CPU simulations.

After [offline installation](platform20.md) and copying the examples, supply your file and a new output directory.

```sh
./sf/bin/python -I examples/online20/replication.py /path/to/conversation_trace.jsonl study-copy
./sf/bin/servefold explore study-copy/off-vs-fixed study-copy/fixed-vs-free study-copy/static-rr-vs-free
```

From a built checkout, use `python3` and `./servefold` respectively at the repository root.

The importer retains shared ancestry at the source resolution of 512 tokens. Each complete block spans 32 simulated pages. It adds the same 513-token seed request to every arm and delays the original trace by 100 ms. The prepared stream has 12,032 requests including the seed. A synthetic dependency graph groups requests into sets of eight with fan-out, join, tool timeouts, retries and priority. Dependency delays, tool timings, copy orders and position-based batch costs are experimental assumptions. All policies use known-length admission. Every arm has 16 replicas, batch width 8, token budget 1,024 and 15,816 pages per replica.

|Arm|Copy orders|Assignment|
|---|---|---|
|off|None|Online KV routing|
|fixed|15 orders of 32 pages from the seed|Replay the first arm's worker per ID|
|free|Same 15 orders|Online KV routing with feedback|
|static-rr|None|Input ID modulo 16, including the seed|

Open the first comparison to isolate copying at fixed destinations. The second comparison allows changes to later worker choices, queueing and dependent arrival times. Locate the first changed worker, inspect visible pages and actual hits, then clear the event ID filter to see copy registration. Compare per-request TTFT and E2E at a joint 4 s and 20 s deadline. The last pair changes routing and copying together. Its gain relative to round robin does not identify the marginal contribution of cache hits. The seed participates in percentiles and SLO counts.

The driver writes `arms.csv`, `summary.json`, raw per-arm results, measurements and three request indexes. The legacy route log lacks a dispatch ordinal, so equal-time changes use the lower input ID as a deterministic display order. A first change is a navigation aid. Causal interpretation depends on the controls.
