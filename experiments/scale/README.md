# Public scale experiments

After `make` and [preparing the public scale windows](../workload/README.md), run from the ServeFold root with one available logical CPU. Linux Python 3.10+ is sufficient.

~~~bash
python3 experiments/scale/scale.py out/input/scale --out out/scale
python3 experiments/scale/scale.py out/input/scale --out out/scale --contrast out/ideal/ideal.json
~~~

The first invocation evaluates 24 cells using summary output. All use FCFS, batch 64, no separate prefill chunk limit, 16-token pages and a synthetic position clock. Each configuration is measured once in a new CLI process. `scale.csv` includes wall time, cumulative CPU, native peak RSS, read and indexing times, simulation time, write time and workload statistics. Input conversion is timed separately in the preparation JSON files.

| Source | Request counts | Capacities in pages | Budget | APC |
|---|---|---|---:|---|
| Azure Code | 1k, 10k, 100k, 1M | 8192, 32768 | 2048 | Off |
| Qwen B | 1k, 10k, 100k, 172800 | 8192, 32768 | 2048 | On |
| FreeInference | 1k, 10k, 100k, 120165 | 16384, 131072 | 8192 | On |

The second invocation adds a single no-eviction control on full Qwen B. The conservative capacity sums the maximum pages of every request. It only defines a sufficient control. `prefix_comparison.csv` compares first-admission hits, divided by 16, with all complete input blocks. Reentry hits are separate.

[Wang et al.](https://arxiv.org/html/2506.02634v1#S3) measured ideal reuse over a day and storage over a one-hour interval. The public release has only two hours with relative timestamps. The independent adapter applies the methods of Figures 4 and 22 to complete prompt blocks and reports pages. It tracks each prefix after its first use and until its last use, excluding transient working memory, private outputs and partial prompt blocks. In the simulator a first admission can skip at most floor((prompt length − 1)/16) blocks.
