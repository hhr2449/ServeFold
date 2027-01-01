# Verify the choice and the replay together

Use this example to check a five-user synthetic workflow on a split deployment. It requires the inflight_kv option, host_pages=0 and the audit_study24 script. The script reads retained evidence using only the Python standard library. It does not launch a simulation.

## Run from an installed prefix

Run these commands from a new directory containing the installed sf prefix. The default wait policy holds requests that need a page already being sent to the same decoder. With repeat, each request sends its own unpublished pages and pays for the additional occupancy and bytes. The two plans disable host storage explicitly.

```sh
P="$PWD/sf/libexec/servefold"
S="$PWD/sf/bin/servefold"
for mode in wait repeat; do
    "$S" batch24 --config "$P/examples/audit24/overlap-$mode.json" --out "$mode" --implementation fast
    "$S" study24 pick "$mode" --percent 60 --out "$mode.json"
    "$S" study24 replay "$mode" --selection "$mode.json" --out "$mode-detail"
    sf/bin/python -IB "$P/python/audit_study24.py" --batch "$mode" --selection "$mode.json" \
        --percent 60 --policy "$mode" --detail "$mode-detail"
done
"$S" study24 replay repeat --arm single --out inspect-single
sf/bin/python -IB "$P/python/audit_requests24.py" --full inspect-single/full --requests repeat/arms/single
```

The timing model uses synthetic nanoseconds. Both first token and end-to-end time must be at most 135 ns from initial dispatch. Each user counts once. A cancelled user and its undispatched child remain in the denominator. Three out of five suffice at 60%. With one P, the candidates differ by one decoder.

|Policy|D workers|Long ends|Short ends|Child ends|Passes|PD bytes|
|---|---:|---:|---:|---:|---:|---:|
|wait|1|113|118|139|3|12|
|wait|2|133|110|131|3|16|
|repeat|1|136|110|131|2|16|
|repeat|2|133|110|131|3|16|

Inspect the single decoder in inspect-single/full. The long request starts sending three pages at 48 ns. The short request starts later at 65 ns, finishes its one-page transfer at 105 ns and releases its child at 110 ns. The child uses the newly published page at 126 ns. The long transfer finishes at 128 ns and merges one duplicate page. The full 16 bytes were transmitted. The decoder remains busy with the child until 131 ns. Five more nanoseconds put the long request one nanosecond past its limit. This is why the choice changes from single to dual.

## Check an existing result without running the model

```sh
sf/bin/python -IB "$P/python/audit_study24.py" --batch repeat --selection repeat.json \
    --percent 60 --policy repeat --detail repeat-detail
```

Use the requested threshold and policy as independent inputs. The checker verifies recorded CSV and JSON digests and version, program and source identity. It recomputes per-user success from the recorded times, excludes frozen controls, counts failed live candidates and ranks by worker count, pass count and plan order. The optional detail path is the replay root containing audit.json and full. For a selected requests arm the checker independently projects full records and verifies the batch, arm and replay links. A replay of another successful arm cannot stand in for the selected one.

Omit --detail to verify just the vote, including an incomplete or infeasible result. Omit --policy when deliberately comparing different policies. The checker returns a nonzero status on disagreement. Preserve the whole batch, choice and detail directory. These consistency checks rely on trusted original receipts and cover internal agreement within ServeFold.


## Tell arrival, reservation and readiness apart

Use a fresh directory. This second plan uses four P workers, a long-running D job and three clients waiting on the same decoder. It requires d_order. The default is ready. The reserve and arrival alternatives rank clients only after their input is ready.

```sh
P="$PWD/sf/libexec/servefold"
S="$PWD/sf/bin/servefold"
"$S" batch24 --config "$P/examples/audit24/queue-order.json" --out orders --implementation fast
"$S" study24 pick orders --percent 60 --out order.json
"$S" study24 replay orders --selection order.json --out order-detail
sf/bin/python -IB "$P/python/audit_study24.py" --batch orders --selection order.json \
    --percent 60 --policy repeat --detail order-detail
"$S" inspect24 orders --arm fixed --id K
```

A, B and C arrive in that order. B, C and A acquire D reservations at 53, 59 and 65 ns. C, B and A are ready at 209, 399 and 449 ns. At 489 ns the decoder becomes available. Each job takes 10 ns. Their timeouts are relative to arrival. Only the reservation order lets both B and C finish within their limits and release K. The reserve candidate serves four of five users within the two deadlines. Both other single-decoder candidates serve two. The dual decoder serves all five. At 60%, reserve suffices and costs one fewer worker. The frozen control runs K after a parent timeout. Inspect its original graph to see the blocked barrier.

The replay check reports width_one.first_grants and width_one.contested. It compares the first D grants of attempts that actually started on width-one decoders. Waiting attempts that never started and wider decoders are outside these two counts. The selected arm has five first grants and two contested choices. The checker also compares the queue and clock fields supplied by the installed version against each executed configuration. When all candidates must use a single queue policy, add --order ready, --order reserve or --order arrival. To require a recorded wire clock, add --clock q24 or --clock fractional. Older builds without a clock receipt cannot establish this last condition.
