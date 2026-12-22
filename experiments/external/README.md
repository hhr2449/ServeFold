# External replay and stable decode studies

These optional CPU experiments use three different boundaries.

* `native_study.py` drives upstream BLIS Replay (the full CLI), AISim Rust Replay and ServeFold. The BLIS CLI uses its own kernel and router clock. This comparison reports discrepancies without a speed ratio.
* `aisim_task.py` makes AISim Replay and ServeFold produce the same seven-column request tables and the same four-cell decision under a common fixed clock. `workflow.py` compares the unmodified BLIS scheduler and page pool through a custom client with ServeFold under the integer position clock.
* `decode_study.py` uses real FastDecodeInstance first, then compares algorithms on isolated stable cohorts. The C++ study is an independent implementation of the shared-progress and finish-heap method. It contains no upstream Python code.

The ServeFold release and its examples have no dependency on this directory. Use a clean Linux experiment directory with a checkout or archive of the tested ServeFold revision under `sf/`. Copy this directory to `code/` beneath the experiment directory. The measurements used Ubuntu 24.04, Python 3.12, GCC 13.3, Go 1.27.5, one logical CPU for execution and at most two for builds. Use the tested core revision when reproducing historical numbers. Binary hashes can differ with toolchain, paths and CPU flags.

## Upstreams

Obtain these inputs separately under their own terms. Keep upstream code, downloaded wheels and data outside the ServeFold repository.

* [BLIS](https://github.com/inference-sim/inference-sim/tree/96538ac45cbcc5d6a0fa75b93611910fe5c00ec8), revision `96538ac45cbcc5d6a0fa75b93611910fe5c00ec8`, goes in `blis/`. The checked release uses a vLLM 0.35.0 scheduler and [pool](https://github.com/inference-sim/inference-sim/blob/96538ac45cbcc5d6a0fa75b93611910fe5c00ec8/engines/vllm/core/kv/pool.go#L163-L238). The scheduler client `batch.go` derives from our earlier KVSim batch driver. It disables the historical failed-head patch by using only upstream symbols. The client adds one null block, supplies token identities, handles dependencies, clock and sampling, and calls Add, Schedule and UpdateOrdered. Full BLIS runs instead use `blis-cli replay`.
* [NVIDIA's AISim 0.15.0 Linux wheel](https://pypi.nvidia.com/aisim/aisim-0.15.0-cp311-abi3-manylinux_2_28_x86_64.whl), SHA-256 `fb7214eb94c0c77b9dedce473902d79edc2c1ac7c62b3e4283508c0d0e090f86`. Use the native `_runtime.run_replay_json` interface. The [versioned timing model](https://github.com/ai-dynamo/aisim/blob/2eb0868a65e145d853132cdef86daf26354c1add/crates/core/src/engine/timing.rs#L1569-L1597) prices each nonempty stage. The code uses 5 ms for prefill and 5 ms for decode, so a mixed step costs 10 ms. The supplied table builder also prices pure decode jumps. The wheel identity is pinned separately from the repository tag.
* [Disaggregated Inference Sim](https://github.com/BrendanJamesLynskey/Disaggregated_Inference_Sim/tree/f2d82078388734722d362fb1cb58b1ea47f4bc0a), revision `f2d82078388734722d362fb1cb58b1ea47f4bc0a`, goes in `fast/`. The upstream package metadata lists educational use. See [FastDecodeInstance](https://github.com/BrendanJamesLynskey/Disaggregated_Inference_Sim/blob/f2d82078388734722d362fb1cb58b1ea47f4bc0a/src/disagg_sim/sim.py#L199-L318). The source is used locally, with SimPy 4.1.1.

## Inputs

Place the following public files under `source/`. A local copy suffices. This study derives integer times, length records and page labels. It does not redistribute source traces.

* [Azure Code 2024](https://github.com/Azure/AzurePublicDataset/blob/master/AzureLLMInferenceDataset2024.md) supplies `AzureLLMInferenceTrace_code_1week.csv`. Use the first 16,384 original rows. The matched four-cell tasks reset time independently over rows 1–512 and 513–1024. The 64-row burst intervention changes both the arrivals and the pool size.
* [POLARIS training rollouts](https://huggingface.co/datasets/ftajwar/maxrl_qwen3_4B_base_polaris_rollouts/tree/61b6b417d65fc3a853548fa2caf17a4a8566a2ad/data) supply `step-0001.parquet` and `step-1000.parquet`. Keep file order, set arrivals to zero and intern complete 16-token pages of each prompt plus generated tokens except the last. Prefix identity is chained at replay.
* [PolyTrace Math B](https://github.com/Zhou-jiecheng/PolyTrace/blob/4246156f711a3990e26de1623ef3f726874a1013/dataset/workloads/Model_B_math_data.json) supplies `Model_B_math_data.json`. Only lengths are available. Steps 1 and 185 use original order with simultaneous arrivals. The 512-row scheduler tasks use private identities with caching enabled. No sequence can be preempted given 32 slots, the tested maxima and at least 65,536 pages.
* [WEKA first shard](https://huggingface.co/datasets/semianalysisai/cc-traces-weka-062126/blob/77c0b06982a8982da9effa736bc3c9cad3166819/default/train/0000.parquet) supplies `0000.parquet`. Our historical converter in `weka.py` uses the scope, barrier and conversation rules described by [AISim's WEKA load generator](https://github.com/ai-dynamo/aisim/blob/2eb0868a65e145d853132cdef86daf26354c1add/crates/core/src/replay/loadgen/weka.rs). Keep trees fitting 262,144 tokens per request, then use zero-based trees 40–75 among the 76 retained trees. The resulting 36 trees contain 2,868 requests. Input hashes identify the exact derivative.

## Run from the experiment directory

Choose a free logical CPU in your affinity mask. Go modules and Python dependencies are needed for setup. The following commands leave data, programs and results in the experiment directory.

```bash
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 RAYON_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
export GOPATH="$PWD/gopath" GOCACHE="$PWD/gocache"
bash code/build.sh
python3 -m pip install --target deps numpy==2.2.6 pyarrow==20.0.0 simpy==4.1.1
unzip -q aisim-0.15.0-cp311-abi3-manylinux_2_28_x86_64.whl -d ai
export PYTHONPATH="$PWD/ai:$PWD/deps:$PWD/fast/src"
export GOMAXPROCS=1
CPU=4
taskset -c "$CPU" python3 code/prepare.py source
taskset -c "$CPU" python3 code/native_study.py native common
taskset -c "$CPU" python3 code/native_study.py diag diagnostics
taskset -c "$CPU" python3 code/boundaries.py boundaries
for i in 0 512; do
    taskset -c "$CPU" python3 code/aisim_task.py inputs/az$i.txt az$i-study
done
for name in polaris0001_0 polaris1000_0 private1 private185; do
    taskset -c "$CPU" python3 code/workflow.py single "$name" "$name-ref" R RH
    variant=F
    if grep -q '"exact": false' "$name-ref/comparison.json"; then
        variant=FH
        taskset -c "$CPU" python3 code/workflow.py single "$name" "$name-product" F
    fi
    taskset -c "$CPU" python3 code/workflow.py paired "$name" "$name-pairs" "$variant"
done
for step in 1 185; do
    taskset -c "$CPU" python3 code/decode_study.py decode-$step inputs/math${step}_0.txt
done
# One 12-cell sweep. This upstream case can take many minutes.
taskset -c "$CPU" python3 code/workflow.py single weka_holdout weka R F RH FH blis-batch
```

Use a new destination for each run. The optional `blis-fast` row in the archived WEKA table used a separate patched binary and is excluded from the upstream command above. The local archive retains the patch and exact historical driver. Its failure-probe optimization belongs to that adapted baseline. The original and adapted engines go through identical scoring.

## Read the outputs

Each `freeze.json` records the methods, input and code digests. `process.json` contains the process wall time from spawn to wait, cumulative CPU, argv and Linux ru_maxrss in KiB. Memory is a high-water mark of an individual process, including possible launcher effects. It does not estimate simultaneous aggregate memory. Each pair starts fresh processes after hashing inputs and executables, so filesystem caches may be warm. The AA, AB, BA, BA, AB, AA sequence yields four cross-method comparisons and two absolute AA differences. A direction is marked stable when at least three comparisons agree, the median in each order agrees and the absolute paired median exceeds median AA noise.

For AISim the timed contract includes trace conversion, four empty-pool replays, startup, request CSVs and a decision. Raw Rust results are retained separately during the control run. Timing records omit extra diagnostic serialization. AISim constructs its native JSON in memory. ServeFold exports native CSVs before the common projection. In both cases the common output is ID, send, first admission, first token, completion, cumulative hits across admissions and readmissions counted as preemptions. The matched windows have zero readmissions. Select minimum pages, then minimum width, under 500 ms p90 TTFT and 2 s drain.

For scheduler tasks compare all eight request columns, row counts, logical rounds, admissions, computed tokens, hits, preemptions, simulated finish and the decision. H returns anonymous pages to the free-list head, T to its tail. FH and RH omit only the T build flag. R and F retain T. The POLARIS task requires p90 TTFT within 1,200 s and finish within 1,800 s. The private tasks use 2,000 and 3,000 s. WEKA uses execution p90 within 28,800 s, delivery p90 within 32,400 s, finish within 367,200 s and request p90 TTFT within 2.5 s. The tie order is pages, tree slots, budget.

For the algorithm comparison, each consecutive group of 64 requests gets an empty pool, a single common prefill and no later arrivals. R is the per-round reference. C disables jumps in Array8. P specializes the public finish heap to already-admitted requests, retaining the adaptive 16–4,096 round horizon and per-round position charge. S adds arithmetic summation. F uses the release Array8 path with demand paging. P and S reserve the whole sequence and omit individual step times, energy, power and token intervals. Only compare summaries with summaries. The original Python simulator and the clock adapter retain interval lists. The Python summary adapter removes the two interval construction calls in memory. Compare first-token state, remaining work and finish order on the first cohort, and all eight summary fields across the C++ cohort runs. The three same-time arrival probes test admission only. The Python request arrives prefilled while ServeFold admits the new prompt.

Use `python3 code/native_tables.py .` for the full-tool differences. The cross-study archive can be summarized with `python3 code/tables.py .` and `python3 code/plot_pairs.py .`. The latter uses only the standard library and `pairs.csv`.
