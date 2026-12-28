# Choose an execution path

Start with the output you need. In the installed workspace use `./sf/bin/servefold` before each command. In a checkout use `./servefold` after building. The paths below share data formats where documented. A switch supported by one engine can be invalid in another.

|Question|Command and example|What can interact in one run|Boundary|
|---|---|---|---|
|Which single-worker capacity is feasible?|[search, pick, ask](study20.md#single-worker-selection) with selection.json|Page count, batch width and budget. Preserve candidate order.|TTFT p90 and total finish time in the example. A finish deadline differs from per-request E2E. Alternative page sizes and head reclamation need the full build.|
|Which fixed pool works across windows?|[study](study20.md) then [windows](windows20.md)|Compare policies and pool sizes, deadline margins and cost. Each study can resume a matching checkpoint.|Windows summarizes completed homogeneous pools. Cold starts drop queued work and resident prefixes. Use one continuous trace to preserve them.|
|What happens after I change one dispatch?|[online](online20.md) with pool.json, then [compare and explore](explorer20.md)|Python router or built-in RR, least unfinished or KV. Periodic or delayed feedback. One override followed by online decisions.|Fixed external arrivals and 16-token pages. Actions cannot inspect future work. The engine can use final lengths for reservation only when the configured admission rule grants that information.|
|How does a tool timeout change later arrivals?|[online with interaction](online20.md#graph-feedback-and-retries) and graph.json|Online dispatch, dependencies, tool retries, prefix copies and separate model and graph completion clocks.|Use immediate feedback, position costs and shared prefixes. Fixed owners are excluded from this intervention path.|
|Does a cold replica help?|[study with a lifecycle](study20.md) and scale-study.json|One worker per lifetime. Stop admissions and drain earlier work while other workers continue. A reused slot starts cold.|External arrivals and immediate feedback. Built-in routes only. Omit `--views` because this option uses a Python callback.|
|What changes if a batch runs in another order?|[extend](extensions20.md) with queue.json, rotate.json or trio.json|One native worker with scheduler, admission and batch pricing hooks. Compare grants in events.csv.|Return only legal actions. The demonstrated scheduler requires a grant that fits without preemption.|
|Does host traffic delay PD handoff?|[extend](extensions20.md#evict-from-the-decode-cache) with host.json or evict.json|D-side idle shared prefixes compete for host capacity. Change the victim or let handoff and host traffic use separate links.|External arrivals, known lengths, 16-token pages. The [PD clock](pd20.md) models command service. Validate hardware transfer and receiver costs separately.|
|Will the prediction pick the measured winner?|[device](evidence20.md) then explore with `--device`|Check each measured request against the recorded run, then compare thresholds and routing losses.|Supply a trusted archive and its own forecast and report. An attached measurement does not automatically calibrate another study.|

## Read the evidence

* A visible prefix is a **sampled page count**. Measured reuse is in **tokens** and can include later re-entry. For all worker views request `--views` before a compatible run. Extra logging changes CPU time and output volume.
* A repeated decision can change later loads and arrivals. Preserve the original run and check a forced-original action before changing the worker. The [four-arm replication study](replication20.md) isolates an additional distinction between fixed destinations and free routing.
* Device reports compare each p90 separately and joint per-request success separately. A feasible minimum can change when the definition changes. For the online workflow inspect the configured joint SLO and the fraction required to pass.
* For conversation branches see [turn histories](turns20.md). For grouped generations see [barrier timing](groups20.md). These examples specify lengths and dependencies. They do not sample model output.

## Find the inputs

The internal bundle includes the small synthetic fixtures, the attributed Ouro metadata sample, and the bundled clock. Supply the original [Qwen B](ingest20.md) or [Mooncake](replication20.md) data separately. See [contents and attribution](contents20.md) for source-only experiments, optional dependencies and omitted tables.
