# Explore request-level evidence locally

Run the [small study](study20.md) first. Then start the viewer and open the printed address in your local browser.

```sh
./servefold explore study --port 0
```

The viewer uses local static assets, a loopback HTTP listener and a read-only SQLite index. It never sends an input or report to an external service. Stop it with Ctrl+C. Use trusted local reports and a private workstation. There is no authentication.

1. Select the alternate or original-worker control at the top. You may pass several comparison directories to the same command. Create another pair with `servefold compare BEFORE AFTER --ttft-ms 6.5 --out PAIR` first.
2. Read both misses and recoveries. The same final success rate can conceal a change in who meets the SLO.
3. Choose an outcome or enter a request ID. The first worker change button jumps to the earliest differing matched dispatch in baseline order, including its attempt. If a winner log lacks a dispatch ordinal, equal timestamps use ID order. Without paired decisions, the placement button uses recorded assignments in baseline send time, ID and attempt order. Dispatch order and visibility remain unknown in that case.
4. Inspect the queue, first token and decode segments. Each starts at that request's actual send time. The sampled prefix is in pages and can differ from actual token hits. For PD inspect transferred and restored pages separately.
5. Open Events. Clear the request filter to see batch, copy and link events without an associated request. Filter by event kind, for example retry or register. Sequence fields order ties within a source. An event timestamp alone does not establish a causal relationship.
6. Inspect Model & resources for measurement scope, inference and graph times, and available memory evidence. Missing measurements display an em dash. Click Impact CSV for the indexed comparison's full table.

The UI requests at most 30 impact rows, 100 event rows, or one request's first 200 events per side at a time. No complete workload is embedded in HTML. To offer a previously exported replay ZIP, pass its path with `--bundle`. Only attach a bundle you intend local users to read.

## Record execution cost

On Linux with procfs, add `measure` before `online`, `extend` or `cluster`. Set `--out` explicitly. These two runs also work from the installed example root.

```sh
./servefold measure online --config examples/online20/pool.json --out baseline --events
./servefold measure online --config examples/online20/pool.json --out forced --events --override '{"id":2,"instance":1}'
./servefold compare baseline forced --ttft-ms 6.5 --out pair
./servefold explore pair
```

The wrapper measures the child CLI from launch to exit. It writes `execution.json` afterward. The result is bound to the SHA-256 of `run.json`. CPU and block counts come from Linux wait4 including waited children. Each block is 512 bytes of filesystem I/O accounting. The sampler walks the process tree approximately every 10 ms. Shared pages count once per resident process. Brief peaks can fall between samples, especially when the native command is very short. The JSON includes the largest observed sample gap, missing process reads and the largest individual RSS reported by wait4. A process-tree peak differs from the native virtual memory estimate. None of these numbers are GPU memory.

## Inspect all routing candidates

Request `--views` on each online call, or set `"views": true` in an online configuration or the common section of a study. This opt-in path records one line per dispatch, including the load and prefix count of **every** candidate. Plain runs log only the final worker's observed values.

~~~sh
./sf/bin/servefold online --config examples/online20/pool.json --views --events --out observed
./sf/bin/servefold online --config examples/online20/pool.json --views --events --override '{"id":2,"instance":1}' --out changed
./sf/bin/servefold compare observed changed --ttft-ms 6.5 --out worker-pair
./sf/bin/servefold explore worker-pair --port 0
~~~

Use the working copy of the examples from the [offline guide](start20.md). Select request 2 and compare the two snapshots. Click a worker number or enter an ID to prepare the override argument. The table displays up to 20 workers around the selected ID. Use the argument on a fresh run with the same config and logging options. The page has no write or execution endpoint. Check the original-worker control before interpreting a change.

The built-in rr, least and kv choices use a Python reference callback in this mode, identified by `router.source` equal to python-reference. RR counts actual dispatches. Least minimizes unfinished work, and KV maximizes visible prefix pages then minimizes unfinished work. Ties use worker ID. A supplied Python policy continues to receive its normal view. Lifecycle changes do not support this mode. Logging adds one synchronous callback per dispatch and file size proportional to dispatch count times replica count. Do not use it in a default-path speed or memory comparison.

Each line of views.jsonl contains the request ID, attempt, dispatch ordinal, dispatch time, sample time, current prompt length and a list of [unfinished, visible prefix pages] in worker order. The index checks the digest and reconciles the actual worker with decisions.csv. For a verified single-action intervention with views on both sides, all snapshots up to and including the changed dispatch must match. Later snapshots may differ. The journal records observable inputs only.

## Inspect work already in progress

In a verified comparison with a single override, open the summary below the intervention. The first three rows group earlier dispatches by their status at the action timestamp in the original run. Requests that had finished by then are separate from those with a first output but no completion and those still waiting for their first output. The forced action and later dispatches have their own rows. Groups with no requests are omitted.

The table counts attempts, pairs with comparable latencies, changes in either TTFT or E2E, and each direction of SLO crossing. The headline counts switches in either direction. A net change of zero can hide two groups of affected users. Click the first changed example in a group to inspect the individual records. The first later proposal change uses the baseline dispatch order to break simultaneous ties, even if later dispatches are reordered by a graph. The comparison rejects a changed first or final output already observed by the intervention time.

These are retrospective measurements from two runs. An online policy cannot read the outcome table. A particular later proposal can depend on several effects of the intervention. Check the sampled views and event history before ascribing the difference to load or cache visibility.

## Follow a difference through the event ledger

If both runs logged the same event sources, **First event difference** opens the earliest differing row in display order. Use **Jump · Before** and **Jump · After** to inspect the surrounding events on either side. The highlighted row uses the unfiltered ledger. The row number starts at one. A source's own event ID may start at zero or refer to the row in a source log. Either stream can end before its peer. The comparison records the length of the matching prefix in `comparison.json` under `event_comparison`. Different source sets, empty logs and unrecorded events are reported separately.

A request's ledger link retains its ID and model attempt. If a log omits the model attempt, the viewer links the event only when that run recorded a single attempt for this ID. Clear **Attempt** to inspect unassigned events. Tool retries retain their separate `tool_attempt` in State. **Cause** is the reference supplied by the source. A blank cause stays unknown.

## Audit prefix visibility

If a dispatch sees pages but records zero hit tokens, or sees no pages and later records a hit, expand **Prefix visibility and actual reuse differ**. Each run has its own denominator of completed attempts with both measurements. The two links select the lowest matching ID and attempt in that run. The totals are also in **Model & resources**. A missing decision or hit field leaves coverage unknown.

Inspect sample age, unfinished work, dispatch-to-admission time, visible pages, actual hit tokens and preemptions together. The two presence checks avoid converting cumulative hits into an estimate of the pages available at dispatch. An intervening eviction, a new registration, or re-entry can change the outcome. Use recorded events to distinguish these mechanisms.

## What an intervention check covers

For a single online override, the input determines the number of dispatches. Each ID and ordinal must appear exactly once in each arm. Graph execution can change the order. The intervention checks the order and sampled history through the chosen dispatch. Before it, the same workers must be selected with the same observed states. At the action, a different selected worker can have a different visible prefix and load. Use `--views` on both runs to check the entire choice set through the action.

Forcing the original worker must preserve later decisions, sampled states, output times, hits, preemptions and work. Forcing another worker can change these quantities. A verified pair with no worker-view file covers the chosen workers only. A matched pair cannot independently establish that the simulator or hardware model is correct.

## Compare a cancellation with a completed request

Use two single-configuration `run --requests` directories. Keep each `run.json`, `metrics.jsonl` and `requests_0.csv` together. Run the following in a new directory containing the installed `sf` environment.

```sh
printf 'arrival_ns,input_length,output_length,stop_after,prefix\n0,113,5,2,1 2 3 4 5 6 7\n0,113,1,,1 2 3 4 5 6 7\n' > pair.csv
for t in 9526441 9526442
do
  printf 'id,cancel_ns\n0,%s\n' "$t" > "cancel-$t.csv"
  ./sf/bin/servefold run pair.csv --page-size 16 --pages 8 --batch 1 --budget 128 \
    --apc on --cancel "cancel-$t.csv" --requests --out "at-$t"
done
./sf/bin/servefold compare at-9526441 at-9526442 --ttft-ms 17 --out impact
./sf/bin/servefold explore impact --port 0
```

Open **Incomplete** and select request 0. The first run recorded one generated token at 9,526,441 ns before release at the same boundary. The second run finished after two tokens because the cancellation arrived one nanosecond later, during the final step. The chart ends at the effective cancellation or completion. The time entered in the input can differ from the effective time.

Now open **New miss** and select request 1. It reuses 112 tokens in both runs. Later admission changes TTFT from 14,566,554 to 19,606,668 ns. The summary counts one completion before and two after. A cancelled attempt has no completion latency. Its observed first token remains visible in the detail panel and stays out of the completed-request TTFT distribution. Only pairs with two completions can register a new miss or recovery.
