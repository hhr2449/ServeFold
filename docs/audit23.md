# Audit a measured shortlist

Run `servefold audit23 examples/audit23/choice.json answer.json` from the installed resource directory. Use a new output path. In Python, pass the same JSON object to `servefold.audit23(config)`. The bundled synthetic example returns partial. Both wide and twin pass 3 of 4 and tie. Low has a late request plus a cancellation. Over exceeds the cap. Later finishes outside the time budget. Unseen has no measurement.

Keep one problem, target and clock per document. Candidates declare unique string id, integer axis (zero allowed), positive concurrency and requests. Concurrency must fit both cap and requests. Observations in measurement order reference an id once. Integer span_ns is elapsed time, search_ns defaults to span_ns and can represent a separately measured search cost or zero for a reused observation. budget_ns limits the cumulative prefix. spent_ns includes all submitted costs including invalid probes. Later outcomes cannot affect eligibility. Never put an unmeasured prediction in observations.

Each row has a unique zero-based request id within its candidate. Mark successful completions with status ok, ttft_ns, e2e_ns relative to the same arrival, and positive generated tokens. Every other status counts as failure. Absent rows leave evidence incomplete. The percent threshold applies to **all** planned requests. Optional limits_ns.ttft, e2e, tpot apply jointly per person, including equality. TPOT uses the time after the first token divided by tokens minus one. For one token the two times must coincide to pass a TPOT bound. The optional ttft95 is a separate inclusive linearly interpolated percentile requiring all attempts to complete.

|objective|value, a numerator and denominator pair|
|---|---|
|max_axis|largest witnessed legal axis|
|goodput|joint passes per elapsed second|
|min_device_ns|span_ns times measured world_size|
|min_cost|currency per million completed output tokens, using hourly_micros per device and the reported world_size once|

Costs use span_ns unless the observation specifies a shorter positive billing_ns for a named output phase. Supply the actual number of devices, including independent replicas and pipeline stages. No cost is inferred from the client or listener count. Partial results list the best **observed** choices and all legal unknowns. Insufficient means unresolved with no qualified choice. Only a fully checked list can return selected, tie or infeasible. The scope is the supplied finite list. An equal value keeps every winner. input_sha256 and observation_sha256 bind canonical JSON; authenticating capture provenance remains the caller's responsibility.
