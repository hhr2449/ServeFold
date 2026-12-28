# Installer contents and attribution

See [NOTICE](../NOTICE) and [public source notes](public-source.md). No project-wide open source license has been assigned. This inventory describes the original installer and leaves existing terms unchanged.

|Component|Origin and scope|
|---|---|
|CLI, C++ engines, ABI headers, Python modules, offline viewer, product examples and guides|Project code and documentation. Includes synthetic examples for shared prefixes, agent dependencies, routing, capacity selection, scheduling, admission, eviction, measurement, and offload.|
|examples/ouro.kvt|Derived request metadata. See [source revision and transformation](../examples/ouro.json) and the [sample license](../examples/LICENSE-Apache-2.0.txt). The Apache 2.0 license applies to that sample.|
|profiles/rtx4090-qwen3-8b.bin|A project-fitted timing profile. See the [calibration domain](device.md). No model weights or tokenizer are included.|
|experiments/device20|Selected local CPU import and analysis helpers. The package omits collection services, machine credentials and raw measurements.|
|Runtime and optional tools|User-supplied Linux, glibc, libstdc++, Python standard library with venv and SQLite, and a local browser. A C or C++ compiler is needed only for new native extensions or source builds. The notebook needs no external data.|

The installer excludes the historical AISim cost tables and their dependent example configuration. It includes no competitor software, external measurement archive, live service, private trace, GPU runtime or notebook server. Source-only instructions mentioning tests, specific experimental tools or a Makefile require a complete source checkout. Obtain Qwen, Azure, SwissAI or Mooncake inputs separately and check their terms before exporting traces. An exported study can contain executable policies. Inspect both the policy code and the included inputs before sharing or replaying it.

After installation `sf/libexec/servefold/bundle.json` records the source commit, compiler, flags, libc, build target and SHA-256 of every installed payload file. Use the archive hash supplied separately to check the installer before execution. The payload hashes detect accidental changes. They do not authenticate the supplier.

## Source references

Use [the installation guide](start20.md) and [the mode table](modes20.md) for self-contained examples. The older research guides also link to C++ implementation headers, repository README sections, make targets, tests and experiment directories. Open those references in the matching source archive. Only the three plugin headers and the selected CPU import helpers are installed under src and experiments. The legacy examples/fees18 tables and their dependent examples/api18/pd.json are omitted from the internal distribution. The [split-pool search](../examples/api18/pd-search.json) is included.

## Companion evidence

The full trial archive separately supplies derived Qwen B counts and latency quantiles, processed device summaries from synthetic experiments, the processing version and measurement digests. See the archive README, the [window guide](windows20.md) and the [device guide](evidence20.md). They distinguish a calculation with the included summaries from a new simulation using a separately obtained input, and from collecting new measurements. The archive omits Qwen input rows, device logs, model weights and host credentials.
