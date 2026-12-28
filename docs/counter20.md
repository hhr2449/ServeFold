# Find and explain a routing loss

This experiment compares least unfinished with an online router that can prefer a cached prefix on a worker with one additional unfinished request. Both use the same arrivals, 16-token pages, FCFS, grant admission and integer position clock. Both operate without future output lengths. All requests are synthetic.

After [installation](platform20.md) and copying the examples, use fresh output paths. From a built source tree use `./servefold` and `python3` instead of the installed command and interpreter.

```sh
./sf/bin/servefold counterexample --batch 1 --seed 20 --limit 64 --out witness
./sf/bin/servefold explore witness/impact
./sf/bin/servefold explore witness/rerun
./sf/bin/python -I examples/online20/hidden_length.py witness paired 3
```

For source execution, use `./servefold`. For a comparison with simultaneous service, set `--batch 4` and use a new directory. Each attempted input has 4 to 8 requests, two prefix families, interarrival gaps from 0 to 21 ms, 17 to 65 prompt tokens and 1 to 32 output tokens. Each instance has 32 pages and a 32-token step budget. Each attempt starts empty. Both policies see instantaneous feedback.

The search stops at the first trial where the challenger has a positive visible prefix on the first differing choice and raises both the sum of E2E times and the p90 E2E by the required amounts. The sum must strictly increase. The p90 must increase by more than 5%. With so few requests the nearest-rank p90 equals the maximum. `search.json` retains scores and input digests even if no witness is found. There is no frequency estimate.

A match produces a regenerated input and an independently executed `rerun`. Request and decision tables must match those from discovery. The baseline comparison in `impact` uses 25 ms TTFT and 100 ms E2E for per-request SLO. In the second view, force the original worker as a control, then inspect the alternate assignment and the rest of the online run. A match need not be attributable to a single choice.

## A boundary of the visible information

For the supplied seed and serialized service, a five-request case ends with a choice between worker 0 with two visible pages and worker 1 with none. The last command changes request 3's output length to one and compares both possible last choices in both worlds. It checks all observed views, the policy proposals and the unaffected earlier completion records within each pair. Use it only with a trusted generated policy and a last-request witness.

The last request can reuse 32 prompt tokens and skip one entire step. Its service saving under this position clock is 5,000,000 + 32 × 40,000 + 528 = 6,280,528 ns. When each worker serves one request at a time, there are no later arrivals, the prefix survives and no preemption occurs, the hot worker wins exactly when the extra wait is less than this saving. A tie is possible at equality. This calculation uses the realized wait. The dispatch view omits the predecessor's remaining output.

The two inputs produce identical dispatch histories through the last decision with the same previous assignments. The winning worker changes. A deterministic function of those observations must return the same worker in both cases. It therefore cannot guarantee the smaller realized E2E in both worlds. The statement conditions on the earlier assignments. It does not compare all possible full routing plans. With concurrent service, another request can affect the service time of its neighbor. Evaluate that case directly.
