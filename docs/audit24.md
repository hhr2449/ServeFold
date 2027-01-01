# Independent live24 checks

Use the installed CLI, a new output directory, and only the Python standard library. Here `sf` is the install prefix. Run from outside the source tree.

```sh
P="$PWD/sf/libexec/servefold"
sf/bin/servefold live24 --config "$P/examples/audit24/pressure.json" --out pressure
python3 -I -B "$P/python/audit24.py" --servefold sf/bin/servefold --out receipts
```

To inspect one case, append `--case H07` to the second command. Each case keeps its input, stdout, stderr and original output. Read `receipts/audit.json` for the first difference per case. A mismatch or CLI failure exits nonzero.

## How to read H07

U and V each need one source page and one destination page. W needs only the source. P takes 2 ns per request, D takes 3 ns per additional token and moving a page costs 4 ns.

|Request|P|Waiting for D space|DMA|D|Last token|
|---|---|---|---|---|---|
|U|0–2|0|2–6|6–12|12|
|V|6–8|8–12|12–16|16–19|19|
|W|16–18|0|none|none|18|

V keeps its source page while waiting for D and during transfer. W first runs at 16. Total PD traffic is 8 bytes. At 19 all pinned pages must have returned.

The other synthetic cases cover simultaneous releases, per-parent lags, tool queue expiry and retry, stale dispatch state, in-flight and boundary cancellation, unequal shared traffic, prefix ancestry, changes to a single placement and model retries. H09 and H12 differ only in the parent of K. Changing V from P0 to P1 delays U from 11 to 13 and keeps V at 13. K follows V in H09 and U in H12. Only H12 should shift K by 2 ns. These integer examples check model semantics. They do not provide hardware timings.


## Receipt checks

Each physical ID must map to exactly one input row and attempt. The checker reconstructs outstanding counts from earlier dispatches and visible unlocks. It charges one prompt grant and the declared decode work, checks reservations and publications, then recomputes the pinned pages at every recorded worker timestamp. In these cases there are no simultaneous duplicate page references and no partial cache hits. Tool output is checked against queue and service times. Models that timed out remain in the physical ledger even if a dependent logical row is skipped. H09 and H12 also check the exact joint pass vector, including a first token exactly at the threshold.


## Can a late release hide missed targets?

```sh
sf/bin/servefold live24 --config "$P/examples/audit24/decision.json" --out decision
sf/bin/servefold inspect24 decision --arm live --id X
cat decision/comparison.csv
```

Keep the same four users and dispatch V to P0 once. All users must meet both TTFT ≤ 8 ns and E2E ≤ 20 ns. For this application also require a final batch completion by 28 ns, checked separately from the per-user targets.

|Arm|K arrives|V finishes|X first token|Last finish|Passed|
|---|---:|---:|---:|---:|---:|
|base|13|17|15|26|4/4|
|live|9|23|22|29|2/4|
|frozen|13|20|15|27|4/4|

The override frees U earlier. In the live run K issues at 9 and its transfer shares the link with V from 11 to 19. V keeps both pages of P0 until 20. X arrives at 13, selects P0, waits 7 ns, and gets its first token after 9 ns. V misses the completion target by 3 ns. Freezing K at 13 makes X dispatch before K and puts X on P1. Both misses disappear. Check the `late` label for K. This choice changes even though no frozen release starts too early.

Keeping just one D worker fails the same workload. A full prompt page of V has a private identity even without explicit keys. Once V finishes at 20 this page is idle. The pressure from X triggers a host write, which shares the link with K from 20 to 28. X finishes at 35. Look for kind 1 in commands.csv when reconciling the extra 4 bytes. For these two candidate sizes, retain the original two-D baseline.

