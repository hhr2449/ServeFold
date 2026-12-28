# Resume a routing study

Run from a source checkout after building the native engine. With the offline install substitute `sf/bin/servefold` for `./servefold` and copy the example directory first. Use one writer per study.

```sh
./servefold study --config examples/online20/study.json --out study --max-new 1
./servefold study --config examples/online20/study.json --out study --resume
```

The first command stops after one candidate. No winner is reported for incomplete studies. The resumed study checks the original manifest and completed outputs before reusing the first candidate. It then evaluates the other three and tests both forcing the original worker and forcing an alternate. The example has four tied feasible policies. Selection uses minimum feasible p90 E2E and breaks ties by case order. Inspect `study.json`, `surface.csv` and `control/alternate-diff/impact.csv`.

- Each entry in cases has a unique name and one of route (rr, least, kv) or policy (a trusted single Python file). Policy paths are relative to the study file. A file can read the integer global SEED and a JSON dictionary PARAMETERS during execution. Use a private generator seeded from SEED if needed. Do not depend on changing files, random globals, external services or future data.
- Shared settings go in common. Specify the admission contract explicitly. See [the online API](online20.md) for supported model clocks and sampled fields. The clock, trace digest, candidate order, policy content and parameters, admission, measurement description, driver and engine digests, Python version, logging and SLOs must match on resume. File-based profiles and graph interaction files are fingerprinted separately.
- Each successful cell has a completion marker with file digests. A failed launch can leave a hidden diagnostic attempt. Resume only uses committed directories and refuses altered files. Preserve failed directories and use a new output directory when changing the experiment. Do not replace or edit files during execution.
- The optional intervention object selects the baseline by case and either an explicit id and instance, or first_visible set to true. The latter uses the first decision where the selected worker sees a complete shared page and there is another worker. It forces the lowest other worker ID. No eligible request is reported as not_triggered. The compare command uses the shared per-request TTFT and E2E thresholds. Percentile and token-rate constraints remain separate.
- The user-supplied window string describes the input. To select actual rows, run ingest with start and limit before study. Counts and original identifiers stay in the ingest directory.

## Qwen Bailian B

The public input is separate. See [the pinned source](ingest20.md). Run with QWEN pointing at the unmodified JSONL file.

```sh
./servefold ingest "$QWEN" --format qwen-b --start 0 --limit 4096 --out window
./servefold study --config examples/online20/qwen-study.json --trace window/trace.csv --out qwen-study
./servefold compare qwen-study/cells/least qwen-study/cells/capped --ttft-ms 250 --e2e-ms 5000 --out cap-effect
```

The four-worker example uses the synthetic position clock. It is a controlled scheduling experiment. Use calibrated evidence for device planning. The public data and installation bundle have separate distribution conditions.

## Keep the reporting clock when slicing a trace

For the Qwen example above, compare the last 4,096 requests on four workers. Start with the downloaded input on your machine. The following command uses the installed package after copying the examples. From a checkout use `python3` instead of `./sf/bin/python -I`.

~~~sh
./sf/bin/python -I examples/online20/window_clock.py "$QWEN" clock-study
~~~

The [script](../examples/online20/window_clock.py) uses the position model, 10 ms reports and 2 ms delay. The zero and aligned runs start with empty workers. In the aligned run the first send is the difference between two `origin_ns` values in the [import manifests](ingest20.md#windows-and-time). Thus the interval between any pair of arrivals stays fixed. The absolute timing of report ticks relative to arrivals can change. The script checks that round robin gives identical assignments, latencies and hits in both cold runs.

To include history, add `--history` to the command on the initial run. This also simulates the full 172,800 requests for each of the three policies. Only the last 4,096 contribute to the reported metrics. Earlier requests can change both worker loads and resident prefixes.

In `report.json` inspect `least_minus_capped_ns`. Negative values favor least unfinished by p90 completion latency. Positive values favor the load-capped prefix policy. Under the supplied settings the sign changes between the two cold runs. Compare `joint` separately. It counts requests meeting **both** 250 ms to first token and 5,000 ms to completion, inclusive. This example uses a previously studied trace. It measures sensitivity to when a workload starts.

The continuous experiment covers **four workers only**. See [the aggregate decision analysis](windows20.md#recompute-the-qwen-decision-comparison) for all four windows and the separate versus joint SLO comparison.

## Move a study to another directory

Export from the same software and input used to complete the study. The ZIP includes trusted policy source, any external clock, lifecycle plan or interaction file, a relocatable config, a result table and expected file digests. It omits the input by default. Only include a trace when you have permission to copy it. The following command includes the bundled synthetic input.

```sh
./servefold export study --config examples/online20/study.json --include-trace --out replay.zip
python3 -I -m zipfile -e replay.zip review
./servefold replay review --out reproduced
./servefold explore study --bundle replay.zip
```

Inspect policy files before running a trusted ZIP. Replay executes local Python code. Install the same build and Python version. When the input was supplied on the command line, pass the same `--trace` to export. For a ZIP that omits the workload, pass the corresponding file to replay with `--trace`. The verified summary and the list of differing files are written to reproduced/replay.json. Runtime and memory measurements are excluded from deterministic digests. The original timing logs stay in the original study.

## Cold starts and changing replica availability

```sh
./servefold study --config examples/online20/scale-study.json --out scaling
./servefold explore scaling
```

Use `lifecycle` with an ordered text plan of slot, creation, readiness and stop time. All times are integer nanoseconds. Each line defines a new worker index, even on a reused slot. Use -1 to remain available through the observation end. See [the lifecycle contract](elastic20.md) for event ordering. This mode uses external arrivals, instantaneous feedback and built-in RR, least or KV routing. Supply a ready worker index for an explicit intervention.

Inspect request 4 in the example. Arrival at 33 ms precedes dispatch at 40 ms. TTFT includes the 7 ms wait. A later request can reuse the new generation's cached pages. The event ledger includes create, ready, stop and drained rows with slot and worker index. A stop blocks new assignments. Already assigned work can finish.

The example charges one simulated GPU per worker from creation through drain. Workers that remain available are charged through `scale_end_ns`, including any scheduled events beyond inference completion. `workers` counts generations. `gpu_ns` adds their actual allocation intervals in the plan. `utilization` divides busy time by that sum. These are scenario costs using the configured hourly rate.

## Single-worker selection

Use the page, batch and token budget grid for one worker. The list deliberately starts with a larger pool. The objective is minimum pages and then original ordinal. This workflow uses p90 TTFT and the time to finish the input. The online study above has a separate objective and checks the per-request SLO.

```sh
./servefold search examples/online20/small.csv --grid examples/online20/selection.json --out full --requests
./servefold pick full/surface.csv --ttft-ms 15 --finish-s 1
./servefold ask examples/online20/small.csv --grid examples/online20/selection.json --ttft-ms 15 --finish-s 1 --out direct
```

Both choices should return ordinal 7 with 8 pages, batch 4 and budget 64. Ordinal 8 also fits with 8 pages. Relax the TTFT bound to 100 ms for ordinal 9 with 4 pages or use 0 ms for an infeasible query. Give every new direct query a fresh output directory. To check a discovered online failure at request granularity, see [bounded counterexamples](counter20.md).
