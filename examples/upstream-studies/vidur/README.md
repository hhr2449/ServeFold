# A passing rate can fall outside the next interval

[Vidur #89](https://github.com/microsoft/vidur/pull/89) concerns the update made after an overloaded probe in [CapacitySearch.search](https://github.com/microsoft/vidur/blob/abae7f63aa857300f5cdc6f5e0d27860cd24721b/vidur/config_optimizer/config_explorer/capacity_search.py#L125-L182). The PR includes a deterministic step function. The [probe table](probes.csv) here gives a separate workload-driven example.

## Inspect the first four probes

Read the `old` rows in step order. The initial 4.75 requests/s passes a 5 s scheduling-delay P99 limit. The next two probes fail.

| Step | QPS | Scheduling delay P99 (s) |
| ---: | ---: | ---: |
| 1 | 4.75 | 0.008 |
| 2 | 21.375 | 1,150.515 |
| 3 | 7.71875 | 527.828 |
| 4 | 4.3046875 | 0.008 |

At step 3, halving the failing rate gives 3.859375. This upper bound falls below the passing lower bound of 4.75. Their midpoint is 4.3046875. Retaining the failing rate as the upper bound preserves the interval. The two paths diverge before the third probe because step 2 also triggered the halving rule.

To recover the reported value for each path, take the last passing row. The old search returned 4.94482421875 after nine probes. The revised search returned 5.009765625 after ten. This case demonstrates a reversed interval. It does not imply that every run takes fewer probes or loses a previously accepted result.

## Origin of the data

An isolated copy of the upstream search method queried a ServeFold V22-dev.28 CPU replay at each rate. Each replay used 7,600 equally spaced requests of 4,000 input and 32 output tokens, no shared prefix, eight slots, a 1,024-token budget and 4,096 pages. Arrival time for zero-based index `i` was rounded to the nearest ns from `i × 10^9 / QPS`. The callback returned the linearly interpolated P99 of first scheduling time minus arrival. Search granularity was 2.5%, with at most 20 iterations.

The table records a follow-up on a development workload. It uses the H200 TP2 forward timing profile with the `native-span` replay algorithm. Recalculating the interval needs only this CSV. The external profile, Ray and a full Vidur backend are outside this example.
