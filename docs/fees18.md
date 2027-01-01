# AISim forward estimates for replicas and disaggregated service

The historical commands below need separately supplied measurement files and scripts. Both this export and the installer omit the optional AISim tables, estimator dependencies and the specific examples/api18/pd.json configuration that reads them. Use examples/api18/pd-search.json for a self-contained split-pool example.

The adapter prices a logical TP2 worker on two H200 SXM GPUs using the [AISim 0.15.0 Python estimator](https://github.com/ai-dynamo/aisim/blob/v0.15.0/docs/perf-model/api/python.md) via its native PyO3 interface. One replica has one attention-DP rank. The [measured cell](https://huggingface.co/datasets/ai-dynamo/aisim-data/tree/d52be03b2c3b986921674122d5402eed6a2b8af2/data/fpm/Qwen--Qwen3-32B-FP8/h200-sxm/vllm/0.34.0/pure-tp2/fpm) is Qwen3-32B-FP8, vLLM 0.34.0, BF16 KV, PP1. The forward estimate includes intra-worker communication. Queueing, KV transfer between workers, host scheduling, tokenization and engine update are outside it. The simulator models queueing and the explicit PD link. It does not simulate individual TP ranks.

## Historical invocation with separate TP2 tables

For a runnable local comparison, use `python3 servefold search --config examples/api18/pd-search.json --out split` from the built source directory. The following historical commands require the omitted files.

~~~bash
make bin/servefold bin/servefold-cluster bin/servefold-pd
python3 servefold cluster examples/shared17/requests.csv --config examples/shared17/pool.json --engine step --route kv --period-ns 10000000 --delay-ns 2000000 --fees examples/fees18/cluster.tsv --fees-mode offline --requests --routes --out out/replicas
python3 servefold pd examples/shared17/requests.csv --config examples/fees18/pd.json --engine span --fees examples/fees18/pd.tsv --fees-mode offline --requests --events --out out/pd8
python3 tests/fees18.py
~~~

The [replica pool](cluster.md) represents four GPUs, with 32 usable pages per worker. A 16-token page consumes 2 MiB per GPU for this model. Divide the smallest per-rank free KV budget by that size and round down. The [eight-GPU PD pool](pd.md#eight-gpus-with-tensor-parallelism) accepts either explicit page counts or a remaining KV budget.

## Query new shapes on Linux or WSL

In an environment providing Python 3.11, AISim 0.15.0 and its estimator dependencies, run the following from the repository root. The fetch command downloads two checksummed dataset files and the pinned model configuration. It needs no model weights. Use fresh output directories.

~~~bash
python3 python/fees18.py fetch out/h200
SERVEFOLD_FEES18_EXPORT="$PWD/out/replay.tsv" SERVEFOLD_FEES18_TRACE="$PWD/out/grants.tsv" \
  python3 servefold pd examples/shared17/requests.csv --config examples/fees18/pd.json --fees out/h200/fees.tsv --fees-mode native --requests --events --out out/native
python3 servefold pd examples/shared17/requests.csv --config examples/fees18/pd.json --fees out/replay.tsv --fees-mode offline --engine span --requests --events --out out/replayed
cmp out/native/requests.csv out/replayed/requests.csv
cmp out/native/events.txt out/replayed/events.txt
~~~

Use the same switches for `cluster` with `--engine step`. The native estimator uses the local model metadata cache in the fetch directory. Keep the manifest beside its dataset and metadata for live queries. The SDK can log an unsuccessful search for its default operator database before opening the explicit forward table. The adapter requires `fpm_interpolation` with fallback denied and never applies online updates.

| Mode | Query behavior |
|---|---|
| `native` | Execute one native estimate for each nonempty worker round. Ignore any cached values in the file. |
| `memo` (default) | Reuse exact matches across workers or grid cells and estimate missing shapes. |
| `offline` | Use a trusted export without the SDK. Missing shapes abort the simulation. |

The exported table starts with `SF18_FPM1`, SDK version, model, system, backend, backend version, TP, data revision and SHA-256 of the source Parquet. Subsequent tab-separated lines contain five integer inputs and the rounded duration in ns. The header binds the model identity. It does not authenticate edited prices. Export to a separate new path. A grant trace contains one row per grant and a summary row per query, in simulator execution order across workers. Each summary's first five model columns are the exact rank input. Grant tracing requires individual rounds.

For each grant let u be the resident tokens before computation and k the new tokens. A single-token grant with earlier output counts as decode, including such a grant during recovery. All other grants count as prefill. The key is the ordered tuple of prefill request count, sum of prefill k, sum of prefill u, decode request count and sum of decode u. A mixed round is one SDK query. Convert its returned milliseconds once with Python `round(ms * 1_000_000)` (nearest integer, ties to even). Empty rounds incur zero compute cost. The key is specific to this mapping and fixed estimator.

The 3,227 source points cover 2,279 pure prefill and 948 pure decode shapes, measured with balanced partitions. The grid spans prefill counts 1–4 and total grants 1–8,192. For decode it spans counts 1–256 and past-KV totals 2–872,927. These are marginal ranges, with sparse and conditional support. The native SDK interpolates, composes mixed rounds and can clamp prefill count above four. `prefill_above_grid` counts such requests for estimates. A returned price can therefore represent a proxy for an unmeasured distribution. Per-sequence computation is capped at 40,960 positions. An SDK error or an uncovered offline coordinate ends the run.

The `fees18` result contains cumulative per-process counts. `startup_ns` covers manifest loading and worker readiness. `rpc_inclusive_ns` includes serialization, transport and `native_ns`, which times the native call in the Python worker. The latter two counters overlap. The optional `decode_index_ns` is separate. `span_rounds` counts logical D rounds committed through that index. For grids, take differences of cumulative counters between successive cells. The [4090 whole-step clock](device.md) and Frontier converter in the source archive (experiments/profile/frontier.py) remain separate `--profile` options for replica pools.
