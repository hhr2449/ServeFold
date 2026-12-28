# Account for waiting between generations

This CPU example uses 2,048 recorded generations in [Ouro step 1](../examples/ouro.json). Its grouping and token lengths are trace data. Release barriers, costs and dispatches are simulated. The experiment isolates a scheduling issue in grouped generation. It has no reward function or optimizer.

Run from the working directory in the [offline guide](start20.md) after copying examples. A source checkout uses python3 and ./servefold after make.

~~~sh
./sf/bin/python -I examples/online20/groups.py groups
./sf/bin/servefold explore groups/lane-diff groups/rank-diff groups/wave-diff
~~~

Each arm uses the same four service workers with 2,048 pages each, batch width 16 and 256 tokens per launch. Prefix caching uses 16-token pages. The native engine uses grant admission, immediate feedback and the position clock. It compares minimum unfinished work with KV routing. Parent completions determine the actual send time. A source rank describes the trace producer. It does not select the service worker.

|Mode|A generation in round t waits for|Parents per later request|
|---|---|---|
|lane|The same generation slot on the same source rank in round t−1|1|
|rank|The previous group on its own source rank|8|
|wave|All prior-round groups across the eight ranks|64|

All modes start with 64 simultaneous records. The original input stores 32 groups of eight per rank. The source group index advances by eight within a rank. Do not deduplicate prompts. The 988 recorded truncations stop at their observed lengths. Shared identity can extend into generated tokens, but dispatch only sees the currently eligible prompt prefix. Future output lengths are unavailable to the policy.

### Reconstruct the records

- In each arm, groups.csv reports the original zero-based ID, generation, source group, rank, round and native ID. Use the native ID in requests.csv, decisions.csv and Explorer. Whole-wave barriers need a stable permutation by round and then original ID so every edge points forward. wave-ids.csv records the mapping. No arrival, length or prefix is edited.
- Check every send against the maximum finish of the specified parents. For each of 64 sample chains, the sum of all 32 elapsed send-to-finish intervals and the 31 applicable blocking delays equals the last finish. The script checks both identities and stops on any violation.
- E2E measures time after release including queueing. The 15-second threshold in the viewer is a diagnostic cutoff. It omits synchronization before a request is released. Read drain_ns in results.csv when judging the end of the whole step. A lower E2E percentile can coincide with a later drain.
- wait_rank_ns and wait_wave_ns measure the gap to the last completion of the corresponding cohort, even in a mode that permits earlier continuation. blocking_ns charges only the active barrier and excludes the last round. Its sum across samples is in sample-nanoseconds. Parallel waits overlap.
- For license and transformation details see [the attribution guide](contents20.md). The input has no measured global submission order. These results cannot identify the source system's training throughput.
