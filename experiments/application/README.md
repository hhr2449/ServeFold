# Qwen B capacity selection

Run from the ServeFold repository root on Linux after `make` and [preparing the two Qwen windows](../workload/README.md#qwen-bailian-b). No external packages are needed for the search. Use a fresh output tree. The examples assume four available logical CPUs.

## One decision with fixed limits

~~~bash
./servefold ask out/input/development/qwen_10000.kvt --grid experiments/application/grid.json --subset primary --ttft-ms 1134.695618 --drain-s 8.519182614 --workers 4 --out out/decision
~~~

These limits are 105% of the development default's p90 TTFT and drain, rounded up separately to integer nanoseconds. A candidate must finish every request. Ties at minimum pages use the global ordinal from [grid.json](grid.json). The application fixes external arrivals, a 16-token page, APC, the position-based synthetic clock and no dynamic budget.

The measured development choice was ordinal 322, with 4,896 pages, batch 64, token budget 2,048, no independent chunk limit and FCFS. The same setting fails both original limits in the next window. The [full workflow](#measured-workflow) preserves that outcome.

## Measured workflow

Use `taskset` on supported systems to match your allocated CPUs. For the original measurements the four-worker jobs shared four logical CPUs. The one-worker scale and validation jobs each used one. The bench script records the affinity and the invocation of every child process.

~~~bash
q=out/raw/qwen_traceB_blksz_16.jsonl
app=experiments/application
pilot=out/pilot
work=out/application
python3 "$app/pilot.py" out/input/development/qwen_10000.kvt --workers 4 --out "$pilot"
python3 "$app/search.py" --raw "$q" --pilot "$pilot" --workers 4 --out "$work"
python3 "$app/select_views.py" --out "$work" --pilot "$pilot"
~~~

The pilot fixes the 16 IDs before replay. The next command starts with the raw file, reconstructs the development input, calibrates the default, saves `target.json`, runs the full primary search and looks up the answer. A separate coarse search, cold ask and tighter lookup are recorded individually. `select_views.py` checks complete ID sets and computes the five prescribed views offline. There is no standalone timing for the 8, 32 or 480 cell views.

~~~bash
python3 "$app/search.py" --extend --pilot "$pilot" --workers 4 --out "$work"
python3 "$app/select_views.py" --extended --out "$work" --pilot "$pilot"
python3 "$app/validate.py" --out "$work" --transfer out/input/transfer/qwen_10000.kvt
~~~

The extension evaluates the 8,960 remaining ordinals. `extended/surface.csv` merges both runs for offline lookup. The elapsed column is blank in the merged file because the runs have different time origins. The merger verifies the two manifests apart from the candidate lists and records both source identities. The application compares completed ask rows with the primary surface and checks any early rejection against its exact feasibility. `validate.py` freezes all distinct recommendations, checks the specified development boundaries and replays the recommendations unchanged on the next window. Each selected configuration is compared against the per-round reference using all eight request fields.

## Separate diagnosis and figures

The following retrospective diagnostic is isolated from selection. It estimates feasibility for the second window using the frozen limits. Publication controls compare two chunk limits at sufficient capacity to avoid eviction.

~~~bash
python3 "$app/posthoc.py" --out "$work" --transfer out/input/transfer/qwen_10000.kvt --workers 4
python3 "$app/posthoc.py" --out "$work" --transfer out/input/transfer/qwen_10000.kvt --workers 4 --extend "$pilot/delta.json"
python3 experiments/workload/publication.py out/input --out out/publication
python3 "$app/summarize.py" out
~~~

After the [scale experiment](../scale/README.md), run `python3 experiments/application/plot.py out` with Matplotlib to regenerate all three SVGs and PNG previews. It reads `scale/scale.csv` and `application/{checkpoints.csv,timeline.csv,validation.csv,target.json}` under the argument directory.

## Interpreting costs

- `*.timing.json` covers each fresh CLI process from invocation through exit, including stdout and file output. CPU seconds include the process and its reaped children. Input files may be in the operating system's page cache.
- `workflow.json` records raw-to-answer wall and CPU time including the calibration. Cold ask receives the limits only.
- `timeline.csv` and `checkpoints.csv` use CLI execution timestamps after interpreter startup. An incumbent is certified once all higher-priority cells are resolved. `calibrated.json` bounds these events from the start of calibration using the observed command overhead.
- `jobs.csv` reports both the CLI's sampled process-tree RSS and native peak RSS. The former can miss a peak between samples. Do not sum per-process high-water marks.
- `coverage.csv` reports counts from the actual native engines. Blank counters are unavailable. `distinct.csv` groups equal aggregate outputs. Equal aggregates alone do not imply byte-identical per-request results.
