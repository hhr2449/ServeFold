# Check a device report on a CPU

The device command reads a completed collection, its frozen forecast and the corresponding comparison. It starts no server or GPU job. Keep forecast.json beside seal.json. The comparison for two independent workers is named report.json in the collection workflow. Instructions for generating those inputs are in the source checkout's [device guide](device20.md). An offline installation includes only the local import and analysis helpers.

```sh
./servefold device --archive measurements.tar.gz --seal frozen/seal.json --comparison check/comparison.json --out verified
./servefold explore pair --device verified/device.json
```

Use a trusted archive prepared by the matching collector. The importer rebuilds request records, checks that capacity is released and validates reported dispatch observations for two independent workers. The verifier matches the archive, seal and forecast digests, then recomputes TTFT, E2E and TPOT p90 from the exported rows. Each latency has its own denominator. TPOT excludes single-token outputs. Signed error is 100 × (predicted − actual) / actual. A zero or missing reference has no percentage. The processed JSON retains per-case errors and overall median and maximum absolute percentage errors.

The single-instance decision table keeps the original threshold pairs separate from a sensitivity check using the predicted latency of each candidate scaled to 95%, 100% and 105%. Each threshold is inclusive in integer nanoseconds. The sensitivity check reuses the observed data. It is a diagnostic. False accepts and rejects count individual candidates. Signed extra pages are the minimum predicted feasible capacity minus the minimum observed feasible capacity. A missing minimum on either side gives an unknown difference.

## Check your own SLO

```sh
./servefold device --archive measurements.tar.gz --seal frozen/seal.json --comparison check/comparison.json --ttft-ms 3000 --e2e-ms 3600 --out sensitivity
./servefold explore pair --device sensitivity/device.json
```

Supply both limits in decimal milliseconds. The command truncates fractions below one nanosecond. The study's primary limits remain 900 and 1400 ms. User limits get their own rows. In Model & resources, compare **Observed p90** with **Observed joint**. If three of 36 requests miss TTFT and a different three miss E2E, both p90s can pass while fewer than 90% meet both limits together. The JSON preserves both feasible sets per window, including empty sets. For each case look up the first joint miss in `import/requests.csv` by case and ID.

The suggested checks in `validation_points` keep one witness per window and threshold source. A false acceptance takes precedence, followed by a false rejection. Within each class inspect the largest shortfall on the failing side. If all decisions match, inspect the candidate whose smaller predicted margin is closest to zero. Ties use report order. Margin is the limit minus the corresponding p90. For two replicas inspect the first observed routing difference of each unforced policy in `import/dispatch.csv`. Loss of a selected policy is its **observed** p90 E2E minus the best observed p90 E2E at the same capacity. Each tie has its own loss.

The deployment record comes from the measured engine settings. It includes the step table digest, the original seal time and the collector's recorded start time when available. A collector timestamp at or before the seal triggers a warning. Check acquisition logs and clock synchronization separately. Wall times on different hosts cannot establish command order by themselves. No collector runs from the Explorer.

## Comparing routes

For two independent workers, ranking uses p90 E2E at equal per-worker capacity. Ties remain visible. The free arm uses the simulator's own routing decisions. The fixed arm uses observed assignments and can be inspected only retrospectively. A forced single decision is excluded from policy rankings. A feedback disagreement can change the winner even when batch costs are close. The data do not identify a probability of a correct deployment. Match hardware, model, scheduler, batch limits and traffic before applying the observations to another run.

The source tree also includes an independent connector analysis. Given an existing local G5 archive, run `python3 -B experiments/device20/links_eval20.py link.tar.gz link-report.json`. Its transfer times, time waiting after receipt and KV injection are separate measurements. Check which shared links the real experiment exercised before drawing comparisons with the simulated PD host model.

## Inspect the internal trial reports

If you have the full internal trial archive, it includes five processed reports next to the installer. After completing the small [routing study](study20.md), run this command from the unpacked directory.

~~~sh
./sf/bin/servefold explore study --device evidence/devices/G2.json --port 0
~~~

In **Model & resources**, examine the two-worker results for the 144-page window. Compare the best observed p90 end-to-end latency with the free forecast and the forecast conditioned on observed assignments. The forced change is a separate intervention. The 288-page window used different inputs. Keep policy rankings within one window.

For a capacity question, use G1.json instead. Find private-7 in the user limits. Compare the minimum measured capacity under two p90 deadlines with the minimum under a joint 90% requirement. With 36 requests, four different late requests can violate the joint requirement even if each metric on its own has at most three misses.

The browser pairs a routing study and a device report for inspection. A device report always describes its own recorded cases. It does not calibrate the open study. The source, engine, software, measurement scope and hashes in the report determine where the measured results apply. The installer alone contains no reports.
