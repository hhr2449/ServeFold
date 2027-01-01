# Trace a retry through a batch of decisions

This synthetic example needs a ServeFold installation with batch24. It uses integer nanoseconds. One invocation compares a baseline, an intervention on a retry, a frozen arrival schedule and a control with P storage disabled.

```sh
P="$PWD/sf/libexec/servefold"
sf/bin/servefold batch24 --config "$P/examples/audit24/retry-batch.json" --out review --implementation fast
sf/bin/python -IB "$P/python/audit_batch24.py" --inspect review
sf/bin/servefold inspect24 review --arm arms/move --id R --attempt 1
sf/bin/servefold inspect24 review --arm arms/fake --id K
```

Use `sf/bin/python -IB "$P/python/audit_batch24.py" --out review-sdk` to run the same plan directly through the installed SDK in a new directory. The check stops at the first disagreement.

|Candidate|Retry P|Retry admit|Retry first|R terminal|K arrival|K terminal|Users meeting both limits|
|---|---|---:|---:|---|---:|---:|---:|
|warm|0|29|30|success at 39|40|41|3|
|move|1|28|45|timeout at 52|skipped|skipped|1|
|fake|1|28|45|timeout at 52|40|41|2|
|cold|1|28|45|timeout at 52|skipped|skipped|1|

R issues first. Z arrives at 27 and occupies P0. R times out at 28. Its retry is physical dispatch 2, logical row 0, attempt 1. The original P has a complete page, so waiting until 29 lets R compute one position and finish the model at 37. A two-nanosecond tool call then makes the parent successful. Both the first and second attempts have physical completion records. Only the second returns a successful model result.

Moving the retry to the idle P at 28 costs all 17 positions. The decoder still has one page. All candidates send 12 bytes in total, so transfer volume alone cannot detect the missed deadline. Disabling P storage also leads to P1 through the normal load policy. Check proposed_p and actual_p in dispatch.csv to distinguish these two choices.

The frozen candidate reuses the original schedule for K even though its parent now fails. Read original_graph in the root inspection of K or frozen_barrier in comparison.csv. The extra successful child is marked blocked. Counting it as an executable success would overstate acceptance. The check also verifies that the schedule preserves the retry inside R.
