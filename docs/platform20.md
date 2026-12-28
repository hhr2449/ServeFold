# Offline installation and native extensions

Use a Linux x86_64 machine or WSL Ubuntu with Python 3.10 or later, the Python standard library including venv and SQLite, and a compatible libstdc++ and glibc. The reference build uses Ubuntu 24.04 and GCC 13.3. An existing Python environment stays untouched. Installation needs no network, model or pip. Choose a new directory. Keep the installed environment at its original path.

```sh
python3 -I ServeFold.pyz ./sf
./sf/bin/servefold demo --out first
./sf/bin/python -I -c 'import servefold; print(servefold.__version__)'
cp -r sf/libexec/servefold/examples .
```

The demo runs a built-in two-worker trace and the bundled profile. Inspect `first/000000/requests.csv` and `first/000000/routes.csv`. The recorded winner and the completion refer to the same request ID. Their row positions can differ.

## Build without installing

From a clean exported tree with GNU Make and g++, use `python3 packaging/build.py ../ServeFold.pyz --source COMMIT --pages`. Replace COMMIT with the export's commit hash. The full bundle adds both reclamation orders and 8/32/64-token page variants to the default 16-token engine. Standalone cluster and PD extensions use 16-token pages. The generic build targets baseline x86-64. A clean source export keeps locally compiled machine-specific binaries and private data out of the bundle.

## Diagnose this installation

Use the same trusted installer throughout. Before installing, check the archive against its separately supplied SHA-256. The first command checks internal payload hashes, Python, venv and SQLite. The second inspects a previously installed copy, including its SDK path and CLI version.

```sh
python3 -I ServeFold.pyz --check
python3 -I ServeFold.pyz --check ./sf
```

The second command exits with status 1 on a mismatch. It runs ldd on the packaged executables when available, which helps locate missing shared libraries or unsupported symbol versions. A null loader_checks value means ldd was unavailable. Both checks are local. If the target system lacks a compatible glibc or libstdc++, build the bundle from a clean source export on that system. A new path is required for reinstallation.

## Exercise a scheduling plugin

The library executes as trusted code. Run the following after copying the examples. A C compiler is needed to build your own extension. No compiler is needed for the built-in demo or ordinary routing.

```sh
cc -O2 -fPIC -shared -Isf/libexec/servefold/src examples/extensions20/rotate.c -o examples/extensions20/rotate.so
./sf/bin/servefold extend --config examples/extensions20/queue.json --out fcfs --events
./sf/bin/servefold extend --config examples/extensions20/rotate.json --out rotate --events
./sf/bin/servefold compare fcfs rotate --ttft-ms 16 --out grant-diff
```

The scheduler rotates the current running set and grants at most four tokens per request. Inspect grant order and token counts in events.csv. Its view excludes future arrivals and target lengths. Admission still uses the explicitly configured reservation rule. Unsupported actions fail in the engine. See [the three policy callbacks](policy20.md) for the grant, deferral and prediction contracts. The single-worker configuration accepts `extensions` mapping scheduler, admission and model to one or more compiled libraries. Resolve library paths relative to the config file. A shared library may implement more than one symbol.

## Exercise offload with PD

```sh
./sf/bin/servefold extend --config examples/extensions20/host.json --events --out shared
```

Change the link field from shared to separate in a second copy of the config. Use a new output path and compare the write and read wait_ns fields, the last inference and the final drain. Set `extensions.eviction` to a compiled library implementing the [PD eviction ABI](pd20.md) to choose an eligible key. Eviction must preserve locks, pinned pages and ancestors. Setting host_pages to zero returns to the older path. Omit events and the eviction library in that mode. This model concerns simulated data movement.

## Compare two runs

```sh
./sf/bin/servefold online --config examples/online20/pool.json --out base --events
./sf/bin/servefold online --config examples/online20/pool.json --out forced --events --override '{"id":2,"instance":1}'
./sf/bin/servefold compare base forced --ttft-ms 6.5 --out changes
```

The thresholds in this command apply per completed request. The optional E2E limit is combined with TTFT using logical AND. Both include equality. Deltas are after minus before. A benefit improves at least one latency without worsening the other, harm is symmetric, and mixed means opposite directions. Cancellations, timeouts, unmatched IDs and missing attempts are reported separately. The p90 fields use each run's own completed population. Compare only runs with identical request identities and a common trace. If input digests are unavailable, the report marks the input as unverified.

For the seven-request example, changing request 2 also changes request 3's proposed destination. Requests 0 and 1 are still in flight. Their completion times can change even with an unchanged dispatch prefix. Consult [the online contract](online20.md) for the sampled view. The intervention check requires matching engine, configuration, trace, identifiable policy, complete decisions and a single override. It checks recorded decisions, not hidden engine state.

## Large data

The JSON simulate and search APIs sort TTFT, E2E and TPOT in blocks of 131072. Longer series spill to temporary sorted runs and merge up to the largest requested nearest rank. Each TPOT fraction has denominator at most 2^19. Two distinct such fractions differ by at least 2^-38. The integer key floors the quotient scaled by 2^40, with error less than 2^-40. This preserves order and allows exact reconstruction of the uniquely nearest bounded-denominator fraction. The exported numerator and denominator retain that value. A one-token output contributes no TPOT.

`analysis.json` reports rank scratch bytes, the lengths array, completion bitmap bytes, native request file size and analysis time. These values describe distinct allocations, not process RSS. The lengths and seen arrays retain five bytes per input row. The native engine has additional input and state costs. The JSON simulate option `--summary-only` discards the generated requests.csv after computing exact metrics. Its temporary I/O is still charged. Choose detailed retention when planning to compare individual requests.

`preparation.json` separates trace hashing and input preparation from the per-cell analysis. Its `input_s` includes `trace_digest_s`. It records the number of input variants prepared and the trace file size. Cells using the same checked input still execute independently unless identified by an explicit reuse certificate.

## Length extrapolation for the included 4090 table

Each cluster input scan keeps an additional bit per request. For the matching bundled profile SHA-256, `analysis.json` reports the count, first ID and maximum of prompt plus effective output length above the profile's 2,048-token model limit. The maximum covers the entire input. Stop-after caps apply before this check. This test uses model sequence length. KV capacity uses the last processed position and can be one token smaller.

`outside2048.bits` stores one when a row exceeds that limit. To query ID i read byte i // 8, shift right by i % 8 and mask with 1. The file also accompanies a summary-only result. [Explorer](explorer20.md) uses the request ID even when completion order changes. Analysis of an identical profile loaded by file is supported. Other profiles and synthetic clocks have no supplied envelope. A zero bit establishes only the length condition. Measured batch-shape support and the accuracy of this deployment remain unknown. A single out-of-domain request can change queueing times for requests within the limit.

## Reuse a trusted build on the same machine

The default build uses a clean source export. For a later revision on the same Linux host with the same toolchain, you can provide a trusted pair of earlier local artifacts.

```sh
python3 packaging/build.py ../next.pyz --source CURRENT_COMMIT --pages \
  --reuse ../previous-source.tar ../previous.pyz
```

Use the actual current commit and an earlier Git tar archive with its commit header intact. Check the supplied artifact hashes against your build record first. The builder verifies the previous revision pair and compares the Makefile, source and baseline files, compiler identity, flags and libc. If a build input differs it compiles the targets again. It checks binary hashes before copying a matching target to the clean tree. Make builds missing variants. Files outside the binary directory, including Python modules, profiles, documentation and example inputs, come from the current export. Build from scratch after changes to other system headers or libraries.

## Rebuild the public scale inputs

Obtain `AzureLLMInferenceTrace_conv_1week.csv` from the [Azure 2024 LLM dataset](https://github.com/Azure/AzurePublicDataset/blob/master/AzureLLMInferenceDataset2024.md) under its source terms. The Code trace is a different workload. After installation and copying examples, set AZURE to the path of the Conversation CSV. No NumPy, network connection or development checkout is required for conversion.

~~~sh
AZURE=/data/AzureLLMInferenceTrace_conv_1week.csv
./sf/bin/python -I examples/online20/azure_scale.py "$AZURE" million.kvt --count 1000000
./sf/bin/python -I examples/online20/azure_scale.py "$AZURE" ten-million.kvt --count 10000000
~~~

The [converter](../examples/online20/azure_scale.py) retains file order, arrival intervals and lengths. It assigns rows with at least 32 prompt tokens a two-page key using (zero-based row // 4) modulo 128. These are artificial shared prefixes. Each command checks the packed input against the hash used in the study. Use a new output path. Measure this preparation separately from reading the packed file.

For a summary, run the following in the same directory.

~~~sh
./sf/bin/servefold simulate --config examples/online20/scale-kv.json --trace ten-million.kvt --out large --summary-only
~~~

Inspect `large/summary.json`, `large/surface.csv` and `large/000000/analysis.json`. The archived ten-million run retained about 1.27 MB of task files but needed an 827 MB temporary request table plus about 290 MB of sorted runs. Allow additional space for the packed input and working files. Memory grows with the encoded input. The supplied 4090 table extrapolates for 3,520,298 of these requests by length alone.

For a detailed comparison at one million rows, use the installed SDK and CLI.

~~~sh
./sf/bin/python -I -c 'from pathlib import Path as P; import servefold as sf; sf.simulate(P("examples/online20/scale-kv.json"), trace=P("million.kvt"), out=P("kv"))'
./sf/bin/servefold simulate --config examples/online20/scale-rr.json --trace million.kvt --out rr
./sf/bin/servefold compare rr kv --ttft-ms 250 --e2e-ms 5000 --out paired
./sf/bin/servefold explore paired --port 0
~~~

Look up IDs 0, 499999 and 999999 in Explorer. The frozen [KV configuration](../examples/online20/scale-kv.json) uses sampled load with a 10 ms period and 2 ms lag. [Round robin](../examples/online20/scale-rr.json) does not use these reports. Their difference includes the routing policy and feedback rules. To compare detailed and summary output for one policy, use its same configuration and KVT in both commands and compare `surface.csv`. Avoid timing two concurrent runs.
