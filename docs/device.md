# Using a measured service clock

The bundled table [rtx4090-qwen3-8b.bin](../profiles/rtx4090-qwen3-8b.bin) estimates the duration of a synchronous vLLM engine step, in integer nanoseconds. A run uses CPU only. Example with synthetic arrivals and explicit page identities:

~~~bash
make all head
./servefold run examples/shared17/requests.csv --batch 32 --budget 384 --pages 640 --admission known --engine adaptive --reclaim head --profile profiles/rtx4090-qwen3-8b.bin --requests --out out/clock
sha256sum profiles/rtx4090-qwen3-8b.bin
~~~

Expected SHA-256 is `c98dc2c18f5ad3622d37b8fca8ee3c5b25b9cdbcd3419f6720ec03c9b91d1a2d`. The profile does not set admission, reclamation, limits or hardware. Match these explicitly.

## Measurement domain

NVIDIA RTX 4090, one Qwen3-8B BF16 worker, vLLM 0.31.0 with Torch 2.13.0+cu130, eager FCFS, synchronous scheduling, no tokenizer or detokenization, predetermined generation lengths, no EOS stop. Chunked prefill, prefix caching, full known input reservation, watermark zero, 16 tokens per page. TP and PP are both one. Budget refers to scheduled tokens per step. Give the simulator **usable** pages. vLLM physical count in this setup is one higher for the null block.

The measured worker has a 2,048-token model limit. Use lengths that fit together and preferably budgets at or below 2,048. Measurement support within this envelope is sparse. Native table dimensions allow 64 requests and 4,096 tokens per step. Interpolation and the long-context tail beyond the observed shapes are model assumptions. Input validation enforces engine limits, not this measurement envelope. A multi-replica run using this table assumes identical independent service clocks, without a shared network or compute contention.

## How each batch is priced

Let n be all grants, b the count of one-token grants with earlier output, c their floor mean starting context, and A the sum of 1-based causal positions in the other grants. For k tokens starting after u, add k(2u+k+1)/2 to A. The table stores signed little-endian int64 coefficients, a 4,097-entry token curve T and 64 × 4,096 decode corrections D. This fit charges

~~~text
T[n] + floor((3623 A + 512) / 1024)
     + (b > 0 ? D[b-1,min(c,4095)] + 6 b max(c-4095,0) : 0)
~~~

The curves were fitted to 1,511 training steps using robust regression with piecewise-linear token and width effects. During steady decode c advances by one each round. Prefix sums evaluate such a span exactly. The mixed path sums rounded attention costs with integer arithmetic. [profile.hpp](../src/profile.hpp) implements the general table format. Fit error is separate from the arithmetic equality of jumps and individual rounds.

## Reading the evidence

In the original held configuration grid of 18 cells on each of two 64-request windows, mean absolute percentage errors were 0.64% for output throughput, 1.48% for p90 time to first token and 1.12% for p90 completion latency. Both windows also admitted a simple maximum-settings choice. A shared-prefix pressure test on the first device reached 10.65% error for p90 time to first token. None of these averages guarantees an individual step or a new deployment. The response interval covers the in-process submission/engine loop, excluding model loading, client transport and text processing. The clock fits the whole step. Do not add the nested GPU forward, scheduler and update durations to it.

The separate V17 study includes the capture program `gpu/measure.py`, fitted parameters in `gpu/dev_metrics.json`, export code in `gpu/model.py`, frozen predictions, original frames, control replays and deployment choices. It is unnecessary for running the simulator.
