# Paired experiments

Run from a clean Linux snapshot with the CLI built. All paths below are relative to its root. Each experiment creates fresh result directories. These optional experiments read public traces and can take minutes. Limit native math libraries to one thread. Change the taskset lists to available processors. The simulator uses a single thread per worker.

## Reference and decision boundary

Follow [the FineServe input steps](inputs/README.md#fineserve). The historical aggregate reference is [a 12-row regression table](../../tests/fine-surface.csv). Regenerate the full reference surfaces from the two raw CSVs before asking questions. A surface from a different protocol may not have a compatible identity.

~~~bash
make
a=experiments/ablation
base=out/fine-reference
raw=out/ablation/raw
taskset -c 0 python3 "$a/fine.py" "$raw" tests/fine-surface.csv "$base"
./servefold pick "$base/fine/auto/surface.csv" --ttft-ms 150 --finish-s 47970
./servefold ask "$base/fine/requests.kvt" --grid "$base/fine/grid.json" --ttft-ms 127.397792 --finish-s 47969.340196281 --tiles --out out/exact
~~~

Expect four feasible rows at 150 ms, choosing 4,034 pages with batch 64 and no chunk limit. At 127.397792 ms exactly, ordinal 10 wins with 8,068 pages. Decreasing TTFT by one ns makes this second question infeasible. The 27 FineServe question positions include 24 prior questions, 10 of which contain a zero limit, plus three boundary checks. One pair repeats. Held uses the eight combinations of that trace's own distinct p90 and Finish breakpoints in the factorial run.

## Isolation of costs

~~~bash
mkdir -p out/evidence/{tables,raw}
tab=out/evidence/tables
taskset -c 0 python3 "$a/streams.py" "$base" out/streams
cp out/streams/pairs.csv "$tab/streams.csv"
cp out/streams/summary_ms.csv "$tab/streams_ms.csv"
taskset -c 0 python3 "$a/factorial.py" "$base" out/factorial
cp out/factorial/raw.csv "$tab/factorial.csv"
python3 "$a/analyze.py" "$tab"
~~~

Streams times a new process per cell versus a shared stream with identical 12 independent mode-82 executions and JSON output. Factorial changes mixed advancement, input lower bounds and cross-capacity copying. It keeps pure jumps, tiled batch-width reuse and the global rejection rule fixed. It starts 2,240 fresh queries. Each answer is checked against reference lookup. The first 24 positions are the historical comparison. The other three isolate inclusive limits, a nonzero infeasible boundary and distinct proof prefixes.

## Dynamic, shared and full-surface runs

Prepare all [eleven inputs](inputs/README.md) and the [application including post-hoc results](../application/README.md). Use the default compiler and options below for the offset and diagnostic binaries. The diagnostic build counts operations separately from the timed binaries.

~~~bash
pairs=out/ablation/pairs
cp "$pairs"/*.kvt "$pairs"/*.json "$pairs/profile.bin" .
flags=(-O3 -march=native -Wall -Wextra -std=c++20 -DSTRONG -DCORE7 -DSPAN8 -DTAIL_LRU)
g++ "${flags[@]}" -DREQUEST_OFFSETS src/main.cpp -o bin/offsets
g++ "${flags[@]}" -DCHUNK_DIAG src/main.cpp -o bin/diagnostic
g++ "${flags[@]}" -DREQUEST_OFFSETS -DCHUNK_DIAG src/main.cpp -o bin/offsets-diagnostic
taskset -c 0 python3 "$a/measure.py"
taskset -c 0 python3 "$a/surfaces.py" "$base" out/application
taskset -c 0-3 python3 "$a/decisions.py" out/application
cp pairs_raw/summary_ms.csv "$tab/internal_ms.csv"
cp pairs_raw/observations.jsonl out/evidence/raw/
cp surface_raw/measured.csv "$tab/surfaces.csv"
cp surface_raw/summary_ms.csv "$tab/surfaces_ms.csv"
cp decision_raw/measured.csv "$tab/decisions.csv"
cp decision_raw/summary_ms.csv "$tab/decisions_ms.csv"
mkdir -p out/evidence/application
ln -s "$PWD/out/application" out/evidence/application/application
python3 "$a/evidence.py" out/evidence
~~~

Use a disposable checkout for staged inputs. The offset competitor stores one pause start per decoder. It postpones event updates until resumption. A continuing pause does not incur another write to each member. Both variants use the same payment and page renewal structures. The switch isolates how each represents paused progress.

The shared comparisons first check two complete 10,240-row surfaces against independent execution. One-worker timing uses the 160 primary candidates at 17,408 pages. The decision study compares four-worker queries with no in-run rejection, issued-only rejection and the elapsed deadline cursor. A successful early rejection supplies no detailed metrics. Compare its truth value with a complete row.

`evidence.py` exports operation counters, signed directions and adjacent capacity increases in either latency metric. Missing instrumentation stays blank. For the plots, put [the external study](../external/README.md)'s pairs.csv under out/evidence/external. With Matplotlib installed run `python3 experiments/ablation/plot.py out/evidence`. It produces editable SVG and PNG figures for paired competitors and filtering effects. The [application figures](../application/README.md#separate-diagnosis-and-figures) use the public application output tree.
