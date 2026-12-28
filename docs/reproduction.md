# Reproduction guide

## Self-contained acceptance

Use fresh output directories. No network access, historical checkout or installed Python packages are needed for these commands.

~~~bash
make
./servefold run examples/requests.csv --pages 4096 --batch 64 --budget 2048 --chunk 64 --requests --out out/one
./servefold search examples/requests.csv --grid examples/small.json --workers 1 --out out/surface
./servefold pick out/surface/surface.csv --ttft-ms 500 --finish-s 20
./servefold ask examples/requests.csv --grid examples/small.json --ttft-ms 500 --finish-s 20 --out out/decision
python3 tests/contracts.py out/contracts
python3 tests/decisions.py out/decisions
~~~

The contract cases compare the eight integer columns by request. They exercise publication, ordered arrivals, partial grants, a task tree, no-preemption refusal, reentry, changing budgets and width ties. The decision cases check rollback, early rejection, incomplete surfaces, tampered records and resume. To isolate the anonymous page return rule on the four-request fixture, use the following commands after the contract cases.

~~~bash
make head
./servefold run out/contracts/tail.kvt --pages 2 --batch 1 --budget 64 --reclaim head --requests --out out/head
~~~

The last request hits 16 tokens. Compare with zero in `out/contracts/lru-auto/requests_0.csv`. The final completion times are 20,760,155 and 21,400,291 ns.

For the extended controller, build all page sizes and run the deterministic physical, reference and exact comparisons. The optional final number is random traces per page size. Each case also has a fixed generator seed.

~~~bash
make pages
python3 tests/v15.py out/v15 180
~~~

The script compares round grants, victims, resource counts, clocks and request rows. It covers the three-page counterexample, a hidden copy, boundary cancellation, pressure and wide batches. See [the 1,024-cell study](../experiments/capacity15/README.md) for a full run from the public trace.

## Public workloads

1. [Prepare](../experiments/workload/README.md) Azure Code, Qwen B and FreeInference. Check source versions, data terms and hashes. The data adapters are separate from the simulator.
2. [Measure scale](../experiments/scale/README.md). Collect raw-to-KVT processing separately. The example million-request job uses real Azure requests with APC disabled.
3. [Select capacity and validate](../experiments/application/README.md). The 8, 12, 32, 480 and 1,280 candidate views are nested subsets of the same surface. Holding the limits fixed on the next 10,000 requests is part of the experiment. Use primary plus the disjoint 8,960 rows for a 10,240-combination result. The extra jobs do not time one cold full-grid command.
4. [Compare simulators and decode algorithms](../experiments/external/README.md). A complete replay, a scheduler with a custom client and an algorithm port answer different questions. Apply the same contract before timing.
5. [Run paired ablations](../experiments/ablation/README.md). This includes fresh FineServe surfaces, conditional reuse, an independent offset competitor and workload-specific queries.

## Earlier engine snapshots

| Evidence | Engine revision |
|---|---|
| Public workloads, complete application and external comparisons | 91751c1 |
| Private slices, factorial questions | 2c3a006 |
| Native variants, offset control and shared equivalence | ba1f9f0 |
| Deadline cursor against full and issued-only rejection | 93939d0 |
| Clean WSL and Linux acceptance, head/tail replay and stream lifetime | ab3e2f5 |

Those are the tested engine snapshots. Use the final experiment scripts with a current build for a fresh workflow. The early journals lack the release's full manifest and row digests. Always generate new reference tables with the same driver that performs the lookup. Exact timings depend on the host and build. For a regression compare integer outputs and selected ordinals.

For short performance claims pin both methods to the same CPU set. Alternate AB, BA, BA, AB and measure four A/A pairs. A directional finding requires at least three of four pairs, agreement between order-specific medians and a median difference larger than the median absolute A/A difference. This is a descriptive rule. Report every pair and preserve failures. Compare CPU, process wall time, kernel time and memory independently. The ratio is the median of paired ratios. Subtracting the two method medians need not give the paired difference.

## 0.3 acceptance

Use a fresh build and new output directories. The commands below cover the extra controller variants, task signals, certified searches, rank boundaries and both research models. Existing contract and decision cases above are still applicable.

~~~bash
make -j4 pages
python3 -B tests/v15.py out/v16-controller 180
python3 -B tests/window16.py out/window
python3 -B tests/flows.py out/flows
python3 -B experiments/stability16/check.py
g++ -std=c++20 -O3 -march=native -Wall -Wextra experiments/tier16/tier.cpp -o bin/tier16
python3 -B experiments/tier16/check.py bin/tier16
~~~

To inspect individual values, run the [single-pool examples](../README.md#single-pool-workflows-from-03) and compare the output of run with a fresh run using physical on the same input, policy and clock. Inspect fields from the service contract. Slot addresses and internal loop counts differ. Timing comparisons should also include input conversion, initialization, all replay passes, output and teardown.

## 0.4 release checks

Use a fresh checkout on little-endian Linux or WSL, with GCC 13, GNU Make, coreutils and Python 3.12 as tested. All commands below run on CPU without network access. The tests open temporary workspaces or the specified new directory.

~~~bash
make -j3 all head
./servefold --version
python3 -B tests/errata17.py out/errata
python3 -B tests/prefix17.py
python3 -B tests/cluster17.py
python3 -B tests/pd17.py
python3 -B tests/tier17.py
python3 -B tests/flow17.py out/flow-check
~~~

Run the 0.4 examples in the [README](../README.md). For the decision surface compare complete integer outputs by candidate ID, and detailed cluster rows by request ID. The cluster checker also replays assignments through the one-pool driver. The [profile](device.md) includes an expected digest. The V17 study archives raw measurements and the source archive acceptance log separately.
