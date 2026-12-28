# Two vLLM sweep decisions

These CPU studies used ServeFold V22-dev.28 to estimate how a benchmark setting changes the configuration or rate a user would pick. The CSVs contain aggregate simulation results. You can recalculate the comparisons below by hand. The original timing profiles and per-request traces are outside this example, so the public CLI alone cannot reproduce the exact latencies.

## Finite-rate sample count

[vLLM PR #78302](https://github.com/vllm-project/vllm/pull/78302) makes the finite-rate sample count configurable. With longer trials, the selected rates missed the P99 target on fresh arrivals in 3 of 13 feasible cases, down from 9. The longer trials cost **5.58 times as many search requests** across all 16 cases.

| Requests per finite-rate probe | Passed both holdouts | Missed at least one holdout | Search probes | Search requests |
| ---: | ---: | ---: | ---: | ---: |
| 100 | 4 of 13 | 9 of 13 | 1,657 | 338,500 |
| 1,000 | 10 of 13 | 3 of 13 | 1,889 | 1,889,000 |

**How to read [sample-count.csv](sample-count.csv).** Each workload and latency limit has two rows, one for each probe size. A feasible point is a combination of sequence limit, token budget and rate that meets the limit on both holdouts. Three cases had zero feasible points and both searches returned no selection, shown as blank fields. For each probe size, count rows with `feasible_points > 0` where the larger of `p99_seed17_ms` and `p99_seed41_ms` exceeds `limit_ms`. This gives the misses above. Sum `search_requests` over **all 16 rows** for that probe size, including the three unsuccessful searches.

For example, with 1,800 input tokens, 20 output tokens, 67 shared pages and a 1,000 ms limit, both searches selected 32 sequences and a 512-token step budget.

| Finite prompts | Target req/s | Search P99 (ms) | Seed 17 P99 (ms) | Seed 41 P99 (ms) |
| ---: | ---: | ---: | ---: | ---: |
| 100 | 28 | 839.91 | 2,067.17 | 1,859.75 |
| 1,000 | 23 | 941.98 | 982.38 | 859.08 |

The 28 req/s choice failed both holdouts. The 23 req/s choice passed both. At a tighter 500 ms limit on the same workload, both choices passed and the shorter search delivered more throughput. The lower of the two holdout rates was 11.96 versus 10.97 req/s. This tradeoff supports keeping 100 as the default.

### Search protocol

- The study followed the [auto-tuning loop at `145e89dc`](https://github.com/vllm-project/vllm/blob/145e89dc1f975bc133fafb413bda1ffcea8caf44/benchmarks/auto_tune/auto_tune.sh#L166-L245). ServeFold supplied queueing and service times. The script's server lifecycle and final profiling phase were outside the simulation.
- The four input/output token pairs were 1,800/20 with and without a shared prefix, 4,000/16 and 512/128. The nominal 60% prefix shared 67 complete pages of 16 tokens each. All other tokens were private. Each workload used limits of 500, 1,000, 2,000 and 5,000 ms.
- Each probe started with an empty pool of 32,768 pages. ServeFold's `replay_grid` used `native-span` with a Qwen3-32B-FP8 timing profile for H200 SXM, tensor parallelism 2 and BF16 KV. The sequence limits were 8, 32, 128 and 256. For each limit, the step budgets were 512, 2,048 and 4,096 tokens in that order.
- Each of the 12 configurations first received 1,000 simultaneous requests. If P99 missed the target, the search started at the integer part of displayed throughput plus one and stepped down by 1 req/s to the first pass or exhaustion at 1 req/s. The highest displayed throughput among passing candidates won, with ties going to the first. P99 in milliseconds and throughput in req/s were rounded to two decimals.
- The search used seed 0. After freezing its choices, the study evaluated every integer rate in each configuration's range with 1,000 arrivals each for seeds 17 and 41. It reused the deterministic simultaneous probe for both holdouts. Each row's logical request count is `12 × 1000 + (probes − 12) × finite_prompts`. It excludes holdouts and profiling. For the 28 req/s selection above, 78 probes cost `12,000 + 66 × 100 = 18,600` requests.

## Workload Explorer endpoints

[vLLM PR #78297](https://github.com/vllm-project/vllm/pull/78297) documents how a request-rate sweep overrides the client concurrency limit. The [explorer at `f7096899`](https://github.com/vllm-project/vllm/blob/f7096899436ed16da368e23166aa175aab414acc/vllm/benchmarks/sweep/serve_workload.py#L128-L207) sets the first endpoint's rate and concurrency to 1 and the second endpoint's to the configured prompt count. Intermediate rates use the user's concurrency limit.

**A hand calculation.** Take 96 prompts, a limit of 4 and ten levels. Suppose a synthetic callback returns `min(target rate, concurrency limit, 12)` req/s. The two endpoint commands use (rate, limit) pairs (1, 1) and (96, 96), yielding 1 and 12 req/s. Round the eight interior values of `1 + 11 × i / 9` for `i = 1 … 8` to get 2, 3, 5, 6, 7, 8, 10 and 11. Only those eight commands keep the limit of 4. This example checks the command logic independently of the simulator.

**What changes with a fixed cap?** ServeFold provided completion times to the explorer through a measurement callback. At a client limit of eight, enforcing that limit at both endpoints narrowed the intermediate grid in both workloads. At four, both policies selected the same rate for each workload.

| Requests | Client limit | Upstream target (req/s) | Fixed target (req/s) | Upstream delivered (req/s) | Fixed delivered (req/s) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 96 | 4 | 4 | 4 | 3.7844 | 3.7844 |
| 96 | 8 | 10 | 9 | 8.5903 | 8.1829 |
| 144 | 4 | 5 | 5 | 4.9007 | 4.9007 |
| 144 | 8 | 14 | 12 | 12.3584 | 11.0691 |

Use [endpoints.csv](endpoints.csv) to reconstruct each grid. Round `low_rps` up to an integer and `high_rps` down. Space ten points evenly between them, discard the endpoints, then round the remaining values to integers and remove duplicates. For 96 requests with a cap of eight, the upper bound falls from 15 to 10 req/s. The fixed grid's largest intermediate target is 9, so it misses the upstream choice of 10. The simulated peak in flight at the upper endpoint (`high_peak`) falls from 84 to 8. Users who need a hard cap can specify explicit rates with `vllm bench sweep serve`.

### Endpoint protocol

- The two synthetic workloads used 16 private input tokens per request. The 96-request workload generated 32 tokens per request with arrival seed 0. The 144-request workload generated 24 with seed 73. Each rate used one run. The table includes the client limits of four and eight.
- This study used a separate RTX 4090 step-time profile, 12 active sequences, 288 pages and 384 tokens per step. A FIFO client released a slot on completion. ServeFold replayed the resulting submission times and checked the capped schedule's completion times request by request. Peak in flight counts requests from submission until completion, excluding the end instant.
- The study ranked points by delivered throughput among runs where all requests completed and P99 from scheduled arrival to completion was at most 2,000 ms. Ties favored the lower target. It evaluated the selected target under the user's cap. This scoring rule includes the wait for a client slot. The explorer itself supplies the grid.

## Arrival and timing conventions

For each finite rate `r` and request count `n`, both studies drew `n` intervals with NumPy's `RandomState(seed).gamma(1, 1/r, n)`. They scaled the cumulative times so the last arrival occurred at `n/r` seconds and rounded to the nearest nanosecond. The first interval counts toward elapsed time. Throughput divides completed requests by time from zero to the last completion. P99 uses linear interpolation across per-request elapsed times.

The study revisions above predate the [vLLM base used for the two PRs](https://github.com/vllm-project/vllm/commit/15ed2a49b51113cbb94e5f10b1c2ad35ef31a034). The tables describe synthetic workloads and simulated time. Neither table reports a GPU benchmark.
