# Build the Frontier H200 sensitivity model

The [builder](frontier.py) uses Python 3.10+ and the standard library. Obtain [the pinned Frontier example](https://github.com/NetX-lab/Frontier/tree/6bf5e3412b0af26a3df3b78947fc60a70b3db8b2/data/profiling/vllm/v0.10.2/compute/h200/llama2_7b_dense_example) and keep `attention.csv` and `linear_op.csv` in one directory. The script verifies each file after normalizing line endings and operates offline.

From the ServeFold root, with a checkout of that revision in `../Frontier`, run

~~~bash
source_dir=../Frontier/data/profiling/vllm/v0.10.2/compute/h200/llama2_7b_dense_example
python3 experiments/profile/frontier.py "$source_dir" h200.bin
./servefold run examples/requests.csv --pages 4096 --batch 64 --budget 2048 --chunk 64 --profile h200.bin --requests --out out/profile
~~~

The binary is 2,129,960 bytes. Its SHA-256 is `79dc6676c894feb102e3387a6f431614a8017a27395d6db774513580296496aa`. This reproduces the historical ServeFold example. The builder is specific to the identified model, operator definitions, units, and GPU. All source timing values are public operator medians.

## What one lookup represents

The example covers H200, Llama2-7B dense, 32 layers, FP16, one tensor-parallel worker, FlashInfer, 16-token blocks, and the vLLM v0.10.2 profiling directory. Use it for sensitivity studies. Device kernels, interleaving, communication, host overhead, scheduler behavior and end-to-end service times need separate validation on the target system.

[Profile](../../src/profile.hpp) reads signed little-endian 64-bit integers. The array layout in order is four coefficients, 4,097 fixed costs and a 64 × 4,096 decode grid. The units are nanoseconds except for the attention-pair coefficient, stored in 1/1,024 ns. The four integer coefficients for this example are 1,747,772, 137, 975 and 115.

- The fixed cost uses the total number of tokens in the batch. It combines the embedding once, all remaining linear table medians times 32, and the KV write from the single-prefill shapes times 32. Linear and KV columns are interpolated independently with constant endpoints. The smallest measured KV write shape has 32 tokens.
- Prefill uses a nonnegative fit on 80 single-request shapes. The unconstrained least-squares solution is already strictly positive on this data. For each prefill grant of k at context c, accumulate k(2c+k+1)/2 causal pairs. For the batch, apply the intercept once if there is any prefill, then add the per-token and per-pair terms. A one-position grant on a request with prior output uses the decode class in the simulator.
- Decode uses measured medians for each decoder count 1–64, interpolated along the floored mean context. Endpoint clamping fills the top few cells of the widest batches. Above 4,095 the lookup adds 115 ns per decoder per additional mean context position. This slope is the rounded median of per-decoder slopes from 2,048 to 4,095. It is an extrapolation.
- Mixed batches pay one fixed cost plus both active attention terms. No mixed row participates in calibration. The public measurements do not validate arbitrary chunk shapes, long-context extrapolation or other page sizes.

The timing lookup requires batch width at most 64 and budget at most 4,096. For larger control experiments use the synthetic clock. The binary is an unversioned raw array. Keep the builder, source revision and output hash with results so a future run can reproduce it.
