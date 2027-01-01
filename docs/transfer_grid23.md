# Transfer thresholds for one replica pool

Run a J1 workload at several values of transfer.min_pages. Keep every other setting fixed, including cancellations, the override and the clock. The example has two simultaneous cross-replica transfers. The cutoff is inclusive and counts additional pages available remotely.

```sh
sf/bin/servefold transfer-grid23 sf/libexec/servefold/examples/j1_23/thresholds.json result
```

The Python entry point is `transfer_grid23.run(config, out, method="cover", detail="full")`. Use an external J1 CSV or KVT and a strictly increasing list of positive integer `thresholds`. Omit min_pages, feedback_ns and advance23. The dedicated engine always uses the same buffered event writer and explicit scheduling. For the TP1 clock, use the existing J1 limits. Link times are scenario inputs.

Each numbered directory contains the output for that threshold. The demonstration runs thresholds 1, 2, 3 and 4 with two simulations. At threshold 1 both transfers compete. At all larger thresholds each worker computes locally. Read index.csv for the source threshold, inclusive bounds and the observations defining them. The fail and pass fields identify a request, time in ns, source, destination and two depths. A negative request ID marks a missing bound. Each comparison constrains the threshold, even if a later cost test rejects a transfer. Keep result.json and the source directories to verify provenance.

Methods are `each` for independent execution, `cache` for merging thresholds above the input's maximum possible prefix and `cover` for reusing exactly certified regions. The optional `--detail compact` writes only the headers of events.csv and batches.csv. Other outputs remain available. Use full detail to inspect event histories. A new override or a change in the workload, clock, link or placement requires a new run.
