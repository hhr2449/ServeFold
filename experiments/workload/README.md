# Public traces and KVT1 preparation

Work from the ServeFold repository root on little-endian Linux. The adapters use the original public files directly. Each conversion checks the source SHA-256 or the seven published shard hashes. The output JSON records source, counts, timing, dependencies and the SHA-256 of each KVT1. Keep inputs and outputs outside version control.

## Qwen Bailian B

The [Alibaba release](https://github.com/alibaba-edu/qwen-bailian-usagetraces-anon/tree/5f7439c51ec248a0c585f7d90a41a6f57773b912) contains a two-hour API trace. See [Apache-2.0](https://github.com/alibaba-edu/qwen-bailian-usagetraces-anon/blob/5f7439c51ec248a0c585f7d90a41a6f57773b912/LICENSE) and [Wang et al., ATC 2025](https://www.usenix.org/conference/atc25/presentation/wang-jiahao). The file has 172,800 valid rows in stable arrival order. Keep the published lengths and relative arrivals. Use the first floor(input_length/16) IDs of the prompt as a path in a single-model trie.

~~~bash
mkdir -p out/raw
q=out/raw/qwen_traceB_blksz_16.jsonl
curl -fsSL https://media.githubusercontent.com/media/alibaba-edu/qwen-bailian-usagetraces-anon/5f7439c51ec248a0c585f7d90a41a6f57773b912/qwen_traceB_blksz_16.jsonl -o "$q"
python3 experiments/workload/prepare.py development "$q" --out out/input/development
python3 experiments/workload/prepare.py transfer "$q" --out out/input/transfer
~~~

The first window covers rows [0, 10000) and the second [10000, 20000). Each gets its own trie, time origin and output directory. The [application](../application/README.md) uses just these windows. For the four scale sizes and the [independent ideal prefix analysis](ideal.py), also run

~~~bash
python3 experiments/workload/prepare.py qwen "$q" --out out/input/scale
python3 experiments/workload/ideal.py "$q" --out out/ideal
~~~

## Azure Code 2024

Use the Code file from [Microsoft Azure LLM inference data](https://github.com/Azure/AzurePublicDataset/blob/master/AzureLLMInferenceDataset2024.md) under [CC BY](https://github.com/Azure/AzurePublicDataset/blob/master/LICENSE). Cite [Stojkovic et al., DynamoLLM, HPCA 2025](https://arxiv.org/abs/2408.00741). Skip 200,000 rows, then keep the next continuous million. Use the UTC timestamp at microsecond precision and both published token counts. No prefix IDs are available. The KVT1 header disables APC.

~~~bash
curl -fsSL https://github.com/Azure/AzurePublicDataset/releases/download/dataset-llm-2024/AzureLLMInferenceTrace_code_1week.csv -o out/raw/azure.csv
python3 experiments/workload/prepare.py azure out/raw/azure.csv --out out/input/scale
python3 experiments/workload/audit.py out/input > out/input/audit.json
~~~

The audit also checks that the Qwen scale prefix and the development window have equal paths after renumbering edges in order of first occurrence.

## FreeInference

Use [Harvard MaDSys FreeInference](https://huggingface.co/datasets/harvardMadsys/freeinference_agentic_trace), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), [Nixon et al.](https://arxiv.org/abs/2612.11778) The converter requires NumPy and zstandard. The measured environment used Python 3.13.11, NumPy 2.4.6 and zstandard 0.24.0. Stream the compressed JSONL rather than writing 17 GB of uncompressed records.

~~~bash
base=https://huggingface.co/datasets/harvardMadsys/freeinference_agentic_trace/resolve/f65ece8f88f53e3d4e86766b565b8bc3f79344b1/release/2026-08-23_2026-08-29
mkdir -p out/raw/free
curl -fsSL "$base/manifest.json" -o out/raw/free/manifest.json
for day in 23 24 25 26 27 28 29
do
    shard=2026-08-$day.jsonl.zst
    curl -fsSL "$base/traces/$shard" -o "out/raw/free/$shard"
done
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
python3 experiments/workload/prepare.py free out/raw/free --out out/input/scale
~~~

Flatten tool calls depth first, then sort stably by start_ms. Prompt length equals 16 times the number of complete o200k_base blocks. Completion length comes from provider_tokens.completion and may use a different tokenizer. Remove missing or nonpositive completions, empty block paths and sequences longer than 262,144 tokens in total. The seven model names have separate identity spaces and share a single pool. The resulting 120,165 calls retain external times, including subagent calls. Completion times do not reschedule later arrivals.

## Common representation

Each KVT1 uses integer nanoseconds since its own first arrival. Preserve tie order. Build one radix tree per model when APC is on. Retain only complete prompt prefixes read by at least two requests in the selected window. Collapse adjacent tree edges with identical reader sets. Unique suffixes and generated tokens remain private. Different IDs on distinct paths never merge. The [scale instructions](../scale/README.md) cover the remaining runs.
