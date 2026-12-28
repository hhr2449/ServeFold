# A missing time-to-first-token value can change a capacity choice

[Config Explorer Evaluation #18](https://github.com/inference-sim/config-explorer-evaluation/pull/18) addresses a missing required metric. The PR gives a two-row parser example. Here the search receives a separate [table of 16 simulated rates](latencies.csv).

## Recalculate the decision

Use a TTFT P90 limit of 1,000 ms and an end-to-end P95 limit of 2,000 ms. A qualifying row must have both values finite and at or below the limits. Select the largest qualifying integer rate.

1. With all rows present, 8 QPS passes with 112.88 ms TTFT and 1,609.34 ms end to end. The 9 QPS row fails. Both versions return 8.
2. Replace only the TTFT field above 4 QPS with NaN. Leave the end-to-end values unchanged. When the rejection test is just `value > limit`, NaN does not trigger it. The 8 QPS row still passes that test. Requiring finite values gives 4 QPS, agreeing with enumeration.
3. The old probe order is 8, 12, 10, 9. With the missing-value check it is 8, 4, 6, 5. The initial interval is [1, 17) and granularity is 1 QPS.

## Origin of the data

ServeFold V22-dev.28 simulated 500 equally spaced requests per integer rate, each with 2,048 input tokens and 64 output tokens, no shared prefix, 16 slots, a 1,024-token budget and 4,096 pages. The first arrival is at zero. Latencies are relative to arrival, with linear percentile interpolation. The clock used an external H200 TP2 forward table with the `native-span` replay algorithm.

The missing field was deliberately injected after simulation at half the highest feasible rate. The test assesses the effect of the missing aggregate on the [upstream reader and search](https://github.com/inference-sim/config-explorer-evaluation/blob/9dff800a806f8d5b189dd20c75fb4a45bbcb635e/vidur_runner.py). It provides no estimate of how often a backend loses data.
