# Changes

## 0.7.0 · Unified CPU replay and service workflows

- Access scripted replay from the root with `servefold audit`. Existing run, compare and replay retain their original input formats.
- Bring the replica, P/D, dynamic graph, batch and deployment workflows into the same source and offline package.
- Compare two scheduler revisions on a single workload, inspect first differences, and request isolated verification with matching native control.
- Bind Fast scans to the selected scheduler. A candidate checked against an incompatible revision cannot establish a verified optimum.
- Include input conversion with explicit equivalence limits, offline repricing, schedule interval analysis and a collection of editable examples.
- Include release checks, source manifests and a Linux x86-64 installer. Adopt Apache-2.0 for original project software and documentation. See [NOTICE](NOTICE) for inputs.


## V29 · CPU replay development branch

* Added [standalone replay](docs/replay-v29.md) with a C++ Fast engine, a pinned vLLM simulation backend and an isolated CPU wheel reference.
* Added four opt-in decode acceleration policies, dependency-aware workloads, per-step comparisons and capacity scans.
* Preserved the V22 root CLI. The V29 module uses its own Python package version, `0.6.0.dev29`. The source tags `servefold-v29-accepted` and `servefold-v29-r1` identify the initial CPU evaluation and the documentation revision.

## V22-dev.28 · public source snapshot

The simulation implementation is from the V22-dev.28 integration archive. This export adds [upstream case studies](examples/upstream-studies/README.md) and source build instructions. External performance tables and selected trace extracts are omitted. See [distribution notes](docs/public-source.md).

* Fixed the public input converter to scope shared page IDs by the full ancestor path. Earlier Qwen, Ouro and POLARIS conversions could conflate equal blocks in distinct prefixes. Regenerate affected converted inputs from the original trace.

* Transfer studies now require a target window or explicit each_window consent. Targets retain the original row, request identity and arrival. Reports show joint and marginal counts.
* Added public workload readers, shared-model capacity examples, stage and migration reports, multi-policy interventions and a cross-window budget query.
* Added decoder choice under a bounded single-pool model. A request that cannot fit even when alone is excluded from speculative verification.
* CLI examples and the SDK use the same offline installation. Research commands with external inputs list them in the corresponding guides.

* Unified online, placement and paired intervention studies, device calibration and resource evidence.
* Added exact in-engine statistics, compact KVT1 input and optional offline threshold queries.
* Restricted replay capacity reuse to preserve the billed decode shape.

## v0.9.0-rc1 · internal evaluation

* Added offline installation and a Python callback with live dispatch views, explicit one-action overrides and closed-loop replay.
* Added C ABI extension points for routing, scheduling, admission, decode cache eviction and batch timing. The supported combinations and engine modes are listed in [the guide](docs/extensions20.md).
* Added shared-link host offload for split service and explicit worker lifecycles. These modes have separate trace and feedback requirements.
* Added workload ingestion, turn histories, synchronized generation examples, resumable comparisons, exact disk-backed latency ranks, a local Explorer, export and replay.
* Added offline measurement import. Validate hardware and scheduler assumptions before using cost predictions for deployment.
* Start new study and search directories. Hashes include the driver, executable and inputs. Earlier release measurements describe their original software and workloads.

## 0.5.0-rc1 · 2026-12-24

Local candidate based on 419e1fb. Rebuild all native executables and start new search directories.

* Added KV routing logs, historical filters, residency and load indexes, actor-local sparse storage and shared-capacity certificates. Existing routing defaults remain unchanged.
* Added `certify` for exact multi-window KV price ranges, minimum replicas and a concrete value witnessing any failed candidate.
* Added integer threshold and continuous linear routing policies. Exact search can partition all counts and parameters of a fixed cold template. A grid can reuse the same dispatch sequence even when an internal routing branch changes.
* Added a live cluster replay mode with dynamic graph sends, timeout, retry and gated cross-worker replication. Drain retains actual release times.
* Added the TP2 AISim fee adapter, an example disaggregated eight-GPU pool, JSON search and a Python API. Old commands remain available.

## 0.4.0-rc1 · 2026-12-24

Based on 0.3.0-rc1 (09cd5f1). Local release candidate.

* Independent replicas with per-instance limits, six routes, stale feedback, compressed queues and keyed results. Exact reader cuts, bounded earliest delivery, recoverable isolated execution and direct insertion into projected stage schedules support different workloads.
* Two controlled link models for split serving and GPU/CPU residency. Each has a detailed execution mode and an independent checker.
* Tool queues and timeouts in task graphs. Optional shared prefix labels in public CSV inputs for the single-pool and cluster commands.
* A measured step-cost profile for one eager, synchronous Qwen3-8B deployment on an RTX 4090. The default clock stays synthetic.
* Nonnegative event times include the largest signed 64-bit value. The engine keeps hypothetical charges wide. A calendar may not publish a same-time, zero-charge future launch at a routing observation.
* Revised memory categories distinguish static input and index, live state, work space, statistics, output buffers and engine objects. The count of restored positions can include earlier hits.
* Use a new output directory for this version. The manifest version is part of search identity.

## 0.3.0-rc1

Introduced streaming execution, feedback graphs, optional rank replay and verified reuse across capacity and scheduling candidates.
