# Trace a request through a live24 run

Use the installed commands from a new directory. No network or accelerator is needed.

```sh
S="$PWD/sf/bin/servefold"
P="$PWD/sf/libexec/servefold"
"$S" live24 --config "$P/examples/live24/feedback.json" --out trial
"$S" inspect24 trial --verify
"$S" inspect24 trial --arm base --id join
"$S" inspect24 trial --arm live --id join
"$S" inspect24 trial --arm frozen --id join
"$S" inspect24 trial --arm live --id worker --attempt 0
```

Use the original string ID from the configuration. Model attempts count from zero. Without an attempt filter the response includes every dispatched attempt, or an empty list if dispatch was skipped. Omit --arm when reading a single execution. In a comparison, base uses the original policy, live applies the intervention with dynamic releases and frozen applies it with the original first releases. Tool and model retries still run. Read comparison.csv for the frozen schedule's parent violations. The frozen arm itself has no parent gates. In that arm, floor_ns gives the frozen arrival. original_graph shows the original floor, parents, release bound and early/late decision using parent completion times in the same frozen arm.

In the included example, moving worker to P0 lets its tool finish by 8 ns. Join starts at 8 ns in the live arm and 10 ns in the other two. Its physical number changes with the arrival order. End-to-end time falls from 13 to 12 ns. Both service limits apply to the same request, including the endpoint. The birth floor in floor.json removes this difference.

```python
import servefold as sf
record = sf.inspect24("trial", "join", arm="live")
print(record["parents"], record["logical"])
for item in record["attempts"]:
    print(item["dispatch"], item["visible"], item["reservations"])
    print(item["intervals"], item["commands"], item["service"])
```

Time values are integer nanoseconds. Queue intervals use arrival to P admission, D selection to D reservation when observed, and transfer ready to first decode. The service table reports each link and the delay before first service. A zero queue does not imply exclusive bandwidth. In the live example the first segment for join has weight/total_weight of 1/1 at 10–11 ns and the second has 1/2 at 11–17 ns. Read slices to distinguish them. Grants show compute tokens. Wait events describe the resource observed while blocked. Overlapping intervals must not be summed. Tools use the native server index. Starting with V24-dev.4, source.csv shows P admission, D selection and reservation, and P unlock for each dispatch. p_hold_ns includes compute time. At reservation the source returns acquired_pages minus pd_pages. Remaining pages return at unlock. If no reservation occurred pd_pages is -1. On cancellation, inspect the gap between requested stop and physical release. Inspect an attempt's events to see unlock and publication separately.

With prefill_cache enabled, prefill gives the visible hint, actual reused pages, computed positions, D hits and PD pages for each attempt. For resident routing, compare resident across workers with the selected worker's prefill row. A delayed eviction can change the winning worker. Check owned_notifications on the original publisher for publication and eviction times. The reporting delay never holds a physical page in cache. See [usage and scope](support24.md) and [cache checks](audit-cache24.md).

The public live24 API writes receipt24.json beside the summary. It binds recorded CSV and JSON files by relative path and SHA-256 and identifies the running build. Keep the receipt with the results and store its digest separately when sharing. Both inspection and verify24 read every recorded file for integrity. They do not resimulate the graph or check the model against hardware. A receipt copied together with altered digests cannot authenticate its own source. Input binaries and native compiler scratch files are outside this receipt.

```python
print(sf.verify24("trial"))
```

For prefill_coalesce=true, batch_in identifies the page ranges received from each producer and batch_out the ranges supplied. peer holds the other original string ID and attempt. id and producer in each range remain physical dispatch numbers. These rows represent work saved inside a batch. Delayed cache notifications refer to pages published after a batch.

With observability=compact, inspect24 reports work instead of grants, service and slices. The original rows are unavailable. For per-hop timings or individual grants, rerun with observability=full. A wait event with reason d_slots indicates the decoder could not accept another reservation.

With d_reservation=step, match each acknowledgement to its command by serial. received_ns records wire completion. ack_ns records the decoder boundary that releases the transfer. The added wait_ns is not part of link service. A d_step wait event concerns the scheduling boundary. batch_in and batch_out may include prior_pages computed by a producer in an earlier round and used when this producer completes its prompt.

In a batch, use the root with --arm NAME for original dependencies and frozen release checks. You can also open arms/NAME on its own to inspect the exact configuration that ran. Only the root has the original comparison table. A partial batch keeps failure.json for each failed candidate and independent receipts for completed candidates. Verification checks outcome labels against the sealed root summary.

Poll mode also records decoder acknowledgements. source_ack lists PD transfers whose P release waited for the local step. individual_charges contains only entries with an identifiable single dispatch. Read charges.csv for shared batch costs.
