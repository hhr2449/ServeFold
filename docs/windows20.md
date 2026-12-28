# Select a policy across independent windows

Use the synthetic example after [installation](platform20.md) and copying the examples. In a built checkout, use `python3` in place of `./sf/bin/python -I` and `./servefold` in place of `./sf/bin/servefold`.

```sh
./sf/bin/python -I examples/online20/multi_window.py experiment
```

This writes four online studies and a ranking. The inputs are two arrival patterns with two and four identical replicas. Each study starts with an empty cache. The strict target is infeasible. Under the middle target, least unfinished, affinity and capped tie at two replicas. The case order selects least unfinished.

## Rescore without simulating

Edit a copy of `experiment/studies.json` in its current directory. Each entry in `studies` names a window and the path to a completed `study` directory relative to the JSON. Keep the same window name and trace digest at different replica counts. Use distinct traces across windows. The paths in the saved ranking config resolve to absolute local directories for subsequent use on this machine.

```sh
./sf/bin/servefold windows --config experiment/studies.json --out different-ranking
```

Supply bands with a name, `ttft_ms`, `e2e_ms` and integer `required_percent` from 1 to 100. A request must meet both deadlines. A candidate must reach the specified fraction separately in every window. The ranking minimizes replicas, then worst-window p90 E2E, then input order. It also reports all primary ties and lowest GPU-time choices. Sets for the three Pareto objectives include all complete candidates, regardless of feasibility. Those objectives are replica count, worst-window p90 TTFT and worst-window p90 E2E.

|File|How to read it|
|---|---|
|`windows.json`|Selections, ties, omitted combinations, trace digests and strict E2E ranking reversals at the same replica count|
|`cells.csv`|Per-window target, count, signed margin, latency, hits and preemptions|
|`candidates.csv`|Failing windows, worst-window latency, Pareto membership and smallest E2E bound that covers all windows at the given TTFT|
|`costs.csv`|Effective GPU time summed over independent runs and costs at each hypothetical price per GPU hour|

The E2E boundary is the required nearest rank with TTFT misses placed above every finite completion time. A blank `min_e2e_ns` means the TTFT bound alone prevents success. A zero margin passes. No approximate ranks are used. Each band consumes its own external sort space.

Only completed static homogeneous pools are accepted. Input, policy, external model, software and checkpoint fingerprints are checked. Different replica counts are allowed. Missing combinations are listed without a rank. No rates, costs or deadlines are inferred for unmeasured devices. Absolute cost depends on the selected price and timing model. A uniform positive price multiplier preserves the ordering by GPU time. Overlapping windows describe scenarios and should not be added to estimate a production bill.

## Keep the feedback clock when slicing a trace

By default the first arrival of a CSV starts at zero. Moving a cold window by 4 ms on a 10 ms reporting grid can change which completion a router has seen. That can even reverse the ranking of two policies. For a sampled policy, choose the time convention before comparing windows.

Set `common.first_send_ns` in each study to the window's first arrival on the full replay clock, including zero for the initial window. For an imported slice, subtract the full import's `manifest.json` value of `origin_ns` from the slice's `origin_ns`. This places the first dispatch on the original time grid and preserves relative arrivals. Workers and prefix caches still start empty. Use the full trace and select IDs from its results to retain earlier history and later arrivals.

All studies in a ranking must agree on whether the origin is explicit. Within one window they must also agree on its value. The report lists explicit origins in `windows.json`. GPU time uses the interval from the first arrival to the last completion. See [online settings](online20.md#first-arrival-on-the-simulation-clock).

## Replay the complete ranking

Use the `experiment` from the first section. To keep the workloads outside the archive, run these commands from the same working directory.

```sh
./sf/bin/servefold export experiment/ranking --out ranking.zip
python3 -m zipfile -e ranking.zip extracted
./sf/bin/servefold replay extracted --trace experiment/traces.json --out reproduced
```

Inspect trusted Python policies before running them. The extracted directory contains the policies, external timing profile if used, study settings, the reference ranking tables and per-study evidence digests. The local `experiment/traces.json` maps each window to a workload path. On another machine, start with `traces.example.json` and supply paths relative to the mapping file. Use the same ServeFold build and Python version. The replay checks all input digests before starting a study.

For these bundled synthetic inputs you can also make a self-contained archive.

```sh
./sf/bin/servefold export experiment/ranking --trace experiment/traces.json --include-trace --out included.zip
python3 -m zipfile -e included.zip with-inputs
./sf/bin/servefold replay with-inputs --out reproduced-included
```

`reproduced/replay.json` lists differing files and final choices. Each `study-NNNN` directory contains the recomputed cells and any controls. Open `reproduced/ranking` for the new per-window table, feasibility boundaries, costs and reversals. Study order follows `studies.json`.

To export from Python, call `servefold.export_windows(ranking, archive, trace=paths, include_trace=True)` with a mapping from window name to input file. Without the last two arguments the archive omits the inputs. Review user-supplied policy code, parameter values, window names and profile permissions before sharing.

## Read a feasibility margin

In `cells.csv`, `ttft_good` and `e2e_good` count requests meeting each limit. `good` counts the intersection, `both_missed` counts those missing both. `separate_pass` checks the two rates separately. For a 90% target this is equivalent to checking both nearest-rank p90s. The selected policy always uses the joint count.

For example, if 9 of 10 requests meet each limit but a different request misses each one, only 8 meet both. The 90% joint target fails by one. Check `separate_only_windows` in `candidates.csv` for windows that exhibit this gap.

For the bundled profile with a 2,048-token length limit, the exact ID mask separates `inside_good` and `outside_good` by prompt plus effective output length. With the outcomes inside the limit held fixed, `needed_outside` is the number of additional successes needed to pass. Compare it to `outside`, the number of requests above the length limit.

| `if_inside_fixed` | Interpretation |
|---|---|
| `pass` | The successes inside the length limit already meet the target. |
| `fail` | Even counting every longer request as successful would miss the target. |
| `depends` | The result depends on the longer requests. See `length_sensitive_windows` for the candidate. |
| `unknown` | The input lacks the recorded length coverage mask. |

This calculation freezes the results for shorter requests. In a live service, longer requests can change their routing, queueing and cache state too. Length coverage alone cannot establish batch coverage or hardware accuracy.

## Recompute the Qwen decision comparison

The internal research archive supplies `evidence/qwen-decisions.csv`. Use a new output name in a directory containing that evidence folder and the installer. The command below assumes `sf` has been installed there.

~~~sh
./sf/bin/python -I sf/libexec/servefold/examples/online20/decision_rules.py evidence/qwen-decisions.csv choices.json
~~~

This [analysis](../examples/online20/decision_rules.py) uses the standard library and the aggregate CSV. It needs no repository, original trace, device or network. The installer by itself omits the research table. The companion [window replay](study20.md#keep-the-reporting-clock-when-slicing-a-trace) uses the separate, complete [Qwen Bailian B input](ingest20.md#qwen-bailian-b) to simulate a real window. It can reproduce the sampling phase effect independently of this table.

The cold runs cover 2, 4 and 8 workers, four policies and four known 4,096-request windows, starting at rows 0, 43,200, 86,400 and 168,704. Only the four-worker configuration has continuous results. The aggregate table has three SLO bands for cold runs and the main band for continuous runs. A percent requirement uses a ceiling. The default 95% requires 3,892 successes per window. A candidate must qualify in every selected window. Ties use minimum replica count, then minimum worst-window p90 completion latency, then the order round robin, least unfinished, affinity and capped.

Two useful controls follow from the same data.

* **One window versus all four.** Counting each deadline separately changes five of twelve single-window choices compared with requiring both for each request. Twice it suggests half as many replicas while missing the joint target. For transfer 1 under 250 ms and 5,000 ms, two capped workers have 3,912 timely first tokens and 4,049 timely completions. Only 3,875 requests meet both. Across all four windows all three winners stay unchanged, although the main band's feasible count drops from eight to seven with joint counting.
* **Cold versus continuous, four workers only.** The main-band choice changes from least unfinished to capped. The worst-window p90 advantage of capped in continuous service is 1.505826 ms, about 0.114% of its own value. All 16 policy-window pass decisions stay unchanged. This comparison cannot determine the minimum worker count under continuous service.

Check `changed`, `all_windows` and `fixed_four` in the output. A different `--percent` provides a sensitivity check on the same data. These are scheduling-model outcomes from previously studied windows. A separate-deadline contract is valid if that is the service requirement.

## Reject a window before searching under a fixed stage clock

A necessary condition can save an entire offline search when the target is impossible. This example uses a different contract from the position model above. Each request arrives at its recorded time. It must deliver its entire recorded output. Each token requires at least one serial stage of 5 ms on that request, including the stage that returns the first token. Different requests can overlap freely. This is the fixed `stages` model.

Let T be the last arrival, t the arrival of one request and d its required output length. That request cannot finish before t + 5 ms × d. The final completion minus T is at least the largest such value minus T. A single request can therefore rule out every configuration with this same timing contract. The [streaming example](../examples/online20/drain_bound.py) reads an imported trace once, retaining the largest value and its row ID. It needs no cache or scheduler state. The importer still validates the original input separately.

After [installation](platform20.md), copying examples and obtaining the [original Qwen B input](ingest20.md#qwen-bailian-b), set QWEN to its path and run the following.

~~~sh
./sf/bin/servefold ingest "$QWEN" --format qwen-b --start 116578 --limit 43200 --out peak
./sf/bin/python -I examples/online20/drain_bound.py peak/trace.csv --drain-ns 20000000000
~~~

Look up ID 43189 in `peak/ids.csv`. The corresponding zero-based source row 159767 arrives 260 ms before the last arrival. Its 7,322 outputs require at least 36,610 ms. The resulting 36,350 ms lower bound exceeds the 20,000 ms limit. The example was derived after measuring this window. A bound equal to or below the limit leaves feasibility undetermined. It does not justify selecting a configuration.

Use only effective lengths for mandatory completions. Cancellation, skipped requests, faster clocks and multiple tokens per stage can invalidate the bound. If output lengths are unknown at dispatch, this offline result is unavailable to the router. A fixed deadline relative to the last arrival is a different objective from a latency quantile.
