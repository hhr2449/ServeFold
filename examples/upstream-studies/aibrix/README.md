# Whose first-token clock?

[AIBrix #4064](https://github.com/vllm-project/aibrix/pull/4064) clarifies the meaning of first-token measurements. The [paired table](ttft.csv) separates the simulation used to choose the experiment from an independent vLLM loopback measurement. All times are milliseconds.

## Recalculate the eight-request example

Each request has 32 input tokens and 36 output tokens. The group starts together. Compare slot limits of four and eight. Require 95% of requests to receive a first token within 500 ms. A group of eight must therefore pass all eight.

| Slots | Simulated service only | Simulated queue + service | Observed engine | Observed client |
| ---: | ---: | ---: | ---: | ---: |
| 4 | 8/8 | 4/8 | 8/8 | 4/8 |
| 8 | 8/8 | 8/8 | 8/8 | 8/8 |

Group the CSV by `slots` and count values at most 500 in `sim_service_ms`, `sim_total_ms`, `observed_native_ms` and `observed_client_ms` respectively. For a queued request, compare `observed_native_ms + observed_queue_ms` with `observed_client_ms`. The two numbers can differ because the client also sees transport and processing overhead. The ordinal within each burst identifies the input, not a guaranteed execution order.

## Evidence boundaries

ServeFold V22-dev.28 and an RTX 4090 timing model were used to select the two limits across seven burst patterns. The table contains only the equal-length eight-request pattern.

The observed columns come from a separate RTX 4090 run with Qwen3-8B BF16, vLLM 0.31.0 in eager mode, chunked prefill, 384 batched tokens and 289 physical blocks. The client measured from request start to the first nonempty streamed text on loopback. These measurements do not include an AIBrix gateway or Prometheus. The result illustrates the effect of clock boundaries in one workload.
