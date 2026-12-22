# Inputs for the paired ablations

Run these preparation commands from the ServeFold repository root in one Bash session. They prepare the input files for [fine.py](../fine.py), [measure.py](../measure.py) and [surfaces.py](../surfaces.py). No simulation runs during preparation.

[prepare.py](prepare.py) reads local data. Each subcommand verifies its subset of [six source hashes](SOURCES.sha256) before conversion and checks its outputs against [the paired run manifest](SHA256SUMS). The files in this directory contain code, instructions and hashes only. Keep downloaded data and derived files local.

The conversion used Linux, Python 3.11.15 and the package versions below. FineServe needs only the standard library and ServeFold's CSV reader. Chutes needs PyArrow. The Frontier table uses NumPy, pandas and SciPy.

~~~bash
set -euo pipefail
tools="$PWD/experiments/ablation/inputs"
raw="$PWD/out/ablation/raw"
pairs="$PWD/out/ablation/pairs"
mkdir -p "$raw" "$pairs"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
python3 -m pip install pyarrow==25.0.0 numpy==2.4.6 pandas==3.0.5 scipy==1.17.1
~~~

## FineServe

Use the [fixed FineServe replay release](https://github.com/hihiztc1/FineServe/tree/8a206db70bb6239af64c35d6172852d68a3cc33e/datasets/replay) for [research purposes only](https://github.com/hihiztc1/FineServe#intended-use). Each inclusive byte range contains the header and the first 8,192 data rows. Preserve the original line endings and any byte order mark. The three files in `$raw` at the end of this step form the input directory for `fine.py`.

~~~bash
base=https://media.githubusercontent.com/media/hihiztc1/FineServe/8a206db70bb6239af64c35d6172852d68a3cc33e/datasets/replay
curl -fsSL --range 0-340546 --max-filesize 340547 "$base/Dense_lt10B.csv" -o "$raw/fine.csv"
curl -fsSL --range 0-360468 --max-filesize 360469 "$base/Dense_10-30B.csv" -o "$raw/held.csv"
cp experiments/ablation/queries.txt "$raw/"
python3 "$tools/prepare.py" fine "$raw" "$pairs"
~~~

[The CSV reader](../../../python/workload.py) keeps arrival order, interprets `timestamp` in milliseconds, converts to nanoseconds relative to the first valid arrival and discards nonpositive lengths. Recorded response times play no role. The two KVT1 files have APC enabled and zero shared prefix IDs. Each accompanying JSON grid lists 12 cells, ordered by capacity multiplier (1, 2, 4), chunk (64, 0) and batch (64, 32). The token budget is 2,048 and the policy is FCFS.

| Input | Retained requests | Dropped | Base capacity in pages | Outputs |
| --- | ---: | ---: | ---: | --- |
| Dense_lt10B | 8,187 | 5 | 2,017 | `fine.kvt`, `fine.json` |
| Dense_10-30B | 8,131 | 61 | 2,335 | `held.kvt`, `held.json` |

## Chutes

Use the [Chutes metadata release](https://huggingface.co/datasets/harvardMadsys/chutes_metadata) by William Nixon, Jon Durbin, Florian Standhartinger, Haryadi S. Gunawi and Juncheng Yang, licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Fetch the selected first row group columns and the footer of the first Parquet shard using the two ranges below. Both ranges are inclusive.

~~~bash
url=https://huggingface.co/datasets/harvardMadsys/chutes_metadata/resolve/85722e694bf7bb8a5a5ccdf70424fa5998372467/data/trace/train-00000-of-00045.parquet
curl -fsSL --range 2154949281-2155997856 --max-filesize 1048576 "$url" -o "$raw/footer.bin"
curl -fsSL --range 0-14714558 --max-filesize 14714559 "$url?download=true" -o "$raw/group0.bin"
python3 "$tools/prepare.py" chutes "$raw" "$pairs"
~~~

The converter selects the first 50,000 calls to `154ad01c-a431-5744-83c8-651215124360` in source order. It excludes 900 missing or early completions and 99 missing or nonpositive length pairs. The length ceiling of 262,144 total tokens removes no further calls. It converts microsecond starts into relative nanoseconds, pools the instances and writes 49,001 private requests with APC enabled to `chutes.kvt`. The 512 and 528 cases share this file. Their epoch settings differ.

## Frontier operator table

Use the [Frontier](https://github.com/NetX-lab/Frontier) H200 Llama 2 7B dense example for vLLM v0.10.2, tensor parallelism 1. The two upstream CSVs contain operator measurements. The resulting table supplies integer simulation costs for the FineServe profile case.

~~~bash
base=https://raw.githubusercontent.com/NetX-lab/Frontier/6bf5e3412b0af26a3df3b78947fc60a70b3db8b2/data/profiling/vllm/v0.10.2/compute/h200/llama2_7b_dense_example
for name in attention.csv linear_op.csv
do
    curl -fsSL "$base/$name" -o "$raw/$name"
done
python3 "$tools/prepare.py" frontier "$raw" "$pairs"
~~~

Use the even prefill and decode rows. Convert per-layer median milliseconds to nanoseconds across 32 layers and count the embedding once. Fit nonnegative prefill coefficients on the features 1, `n` and `n(n+1)/2`. For each decode batch size, interpolate costs at cache lengths 0 through 4,095. The excess-token slope is the median per-sequence slope from 2,048 to 4,095 across batches. The fixed cost adds interpolated linear and prefill KV save costs.

The converter rounds each block to nearest with ties to even. `profile.bin` is 2,129,960 bytes of little-endian signed 64-bit integers in the following order.

| Block | Values |
| --- | --- |
| Intercept, token coefficient, pair coefficient in units of 1/1024 ns, excess slope | 1,747,772 / 137 / 975 / 115 |
| Fixed cost for each token count from 0 through 4,096 | 4,097 |
| Decode table in batch-major order | 64 × 4,096 |

## Complete the paired inputs

Use the [Qwen Bailian B preparation commands](../../workload/README.md#qwen-bailian-b) for `development`, `transfer` and `qwen`. Each 10,000-request window builds its own prefix tree. For `development.kvt` use the development window, since the 10,000-row scale file uses identifiers from the full tree. The `qwen512` case uses all 172,800 rows. [Ouro](../../../examples/ouro.json) and [the master grid](../../application/grid.json) ship with the project.

~~~bash
cp out/input/development/qwen_10000.kvt "$pairs/development.kvt"
cp out/input/transfer/qwen_10000.kvt "$pairs/transfer.kvt"
cp out/input/scale/qwen_172800.kvt "$pairs/qwen.kvt"
cp examples/ouro.kvt experiments/application/grid.json "$pairs/"
(cd "$raw" && sha256sum -c "$tools/SOURCES.sha256")
(cd "$pairs" && sha256sum -c "$tools/SHA256SUMS")
~~~

The manifest covers seven KVT1 files, three grid files and the cost table. Place those eleven files at the top level of the Linux working copy used by `measure.py` and `surfaces.py`, next to `servefold` and `bin/`. Reference surfaces and benchmark outputs are separate from these inputs.
