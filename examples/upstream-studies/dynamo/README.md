# GPU budgets and target coverage

[Dynamo #21547](https://github.com/ai-dynamo/dynamo/pull/21547) concerns the percentage displayed when the target needs more replicas than the budget allows. The [profile table](waves.csv) contains 36 simulated finite batches. Each row is a single-GPU candidate. The columns `p`, `d` and `q` denote prompt length, output length and step token budget.

## Recalculate one row

For `p96-d32-q384-b12` the rate is 13.2774392236699 requests/s. The target is 14 requests/s and the budget is one GPU.

- The replica count rounds up to two. One of two replicas gives 50%.
- The capacity actually represented by one replica covers `100 × 13.2774392236699 / 14`, or 94.8% to one decimal place.
- At a target of exactly twice the per-replica rate both calculations give 50%.

## Inspect the comparison

Group the rows by prompt length and sort each group by descending `tokens/s/gpu`. For each group, call the profiler's `get_best_configs_for_target_load` using TPOT 50 ms, grouping by `parallel`. Supply budgets of 1, 2 and 4 GPUs. Sweep integer targets 1 through 64 separately for `target_request_rate` and `target_concurrency`. Use `seq/s` for the first axis and `concurrency` for the second.

This gives 3 × 3 × 64 × 2 = 1,152 selections. At the study revision `cd289514`, the two variants agreed on the selected configuration in all cases. The budget truncated the requested replica count in 682 cases. When comparing coverage with a 90% screen, the old display excluded 39 rows that qualified under the capacity calculation. Every tested layout could fit at least one replica. The later change for a zero-replica budget was checked by inspection only.

The inputs came from ServeFold V22-dev.28 with 288 pages, a 12-slot limit and a historical RTX 4090 step profile. Each batch arrived at time zero. Throughput is the number of requests divided by the last completion time in seconds. These values exercise the reporting formula under an assumed linear scale-out model. They do not measure sustained deployment capacity.
