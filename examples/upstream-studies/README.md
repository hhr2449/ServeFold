# Upstream studies

These investigations use ServeFold to isolate a decision, a control path or a workload. The links point to proposals and discussions. They do not imply upstream adoption. Each page describes which results can be recalculated from the included data.

| Question | Evidence | Upstream |
| --- | --- | --- |
| Can a cache hit cost more time than it saves? | [Synthetic two-replica replay](vllm-69910/README.md) with runnable inputs and a hand calculation | [vLLM #69910](https://github.com/vllm-project/vllm/pull/69910), independent analysis of a proposed router |
| Can a search fall below a rate it has already accepted? | [Scheduling delays and probe sequence](vidur/README.md) | [Vidur #89](https://github.com/microsoft/vidur/pull/89) |
| What if a required latency is missing? | [Sixteen points and a controlled mask](config-explorer/README.md) | [Config Explorer Evaluation #18](https://github.com/inference-sim/config-explorer-evaluation/pull/18) |
| How much sampling is enough to choose a rate? | [Held-out P99 and request budget](vllm-sweeps/README.md#finite-rate-sample-count) | [vLLM #78302](https://github.com/vllm-project/vllm/pull/78302) |
| Do sweep endpoints change the intermediate grid? | [Two client concurrency caps](vllm-sweeps/README.md#workload-explorer-endpoints) | [vLLM #78297](https://github.com/vllm-project/vllm/pull/78297) |
| How much of a target load fits in a GPU budget? | [Finite-batch profiles and coverage calculation](dynamo/README.md) | [Dynamo #21547](https://github.com/ai-dynamo/dynamo/pull/21547) |
| Which clock includes time spent waiting for a slot? | [Simulated and observed first-token times](aibrix/README.md) | [AIBrix #4064](https://github.com/vllm-project/aibrix/pull/4064) |

Only the first study needs a native build to replay the placements. The remaining tables support offline inspection and independent decision calculations. Repeating the underlying time predictions requires matching profiles. Hardware observations are labeled separately.
