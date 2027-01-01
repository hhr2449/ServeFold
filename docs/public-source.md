# Public source and offline installation

ServeFold 0.7.0 includes the V22 research workflows, V23 replica and split-pool studies, and the completion-driven V24 controller. Run `servefold catalog` to find these workflows and the separate scripted replay backend. See the [installation guide](install31.md) for runtime dependencies, relocation and verification.

## Build the installer

Use Linux x86-64 with Git, Bash, coreutils, GNU Make, GCC and G++ supporting C++20, Python 3.12+ with venv, and SQLite 3.15+. On WSL use the Linux filesystem. From a clean checkout, create the release files outside the checkout.

```sh
set -eu
WORK=$(mktemp -d)
python3 -I -B packaging/v31/build.py "$WORK/dist" --jobs 2
cd "$WORK/dist"
sha256sum -c SHA256SUMS
python3 -I ServeFold.pyz sf
python3 -I ServeFold.pyz sf --check
S=$PWD/sf/bin/servefold
P=$PWD/sf/libexec/servefold
"$S" --version
"$S" research --help
```

A local install includes its own Python environment, native programs, SDK, examples and documentation. For an existing installation, set `S` to its `bin/servefold` and `P` to its `libexec/servefold`. Use a different output directory for every run.

## Choose a split-pool deployment

The synthetic [study](study24.md) has four logical users. A candidate must meet both deadlines for at least three of them. The selector minimizes the total number of prefill and decode workers, then prefers more joint passes and finally input order.

```sh
"$S" batch24 --config "$P/examples/study24/plan.json" --out jobs --implementation fast
"$S" study24 pick jobs --percent 75 --out choice.json
"$S" study24 replay jobs --selection choice.json --out detail
"$S" inspect24 detail/full --id join
```

The expected selection is `smaller`. Check `detail/audit.json` for `matched`. The selected arm releases `join` at 8 ns, produces its first token at 10 ns and completes at 19 ns. Frozen arrivals are diagnostic controls. A partial batch with a failed live candidate cannot establish a final winner.

Keep the complete batch directory. `study24 replay` checks the implementation, source identity, frontend and binary before replay. Use the original installation for older batches or start a new batch from the original inputs with the current executable. The installed manifest records the source tree digest as `source` and the Git commit as `revision`. A direct checkout without a bundle records `source: null` in the V24 receipt.

## Study the same run under different limits

Use the variables above from the installation directory. Each command creates new output paths.

```sh
"$S" simulate --config "$P/examples/api18/cluster.json" --summary-only --analysis archive --out baseline
"$S" recheck --run baseline --slo "$P/examples/research22/limits.json" --out limits.json
"$S" search --config "$P/examples/api18/frontier.json" --summary-only --out grid
```

The archive permits a new threshold calculation on the original outcomes. A different scheduling policy requires new simulation. For placement, try `"$S" research --config "$P/examples/d22/pool-study.json" --out pools`.

## What ships

- The native kernels, CLI, SDK, packaging sources, synthetic inputs, project-fitted profiles and selected evaluation fixtures come from the integrated research version. Some local names and model paths in the example profiles were replaced by portable labels. No backend or hardware credentials are needed.
- The original Azure and Qwen workload extracts used in several placement and deployment studies, their dependent configurations, and external H200, B200 and GB200 pricing tables are omitted. Use the [workload readers](../experiments/workflow22/README.md) with independently obtained inputs. The included [synthetic deployment task](../examples/f22/synthetic-private.json) can be used for a forecast. Judging a forecast requires matching measurements for that exact task.
- The [upstream examples](../examples/upstream-studies/README.md) include a small synthetic routing replay and tables of recorded results. A table can support independent recalculation of a decision even when repeating the original simulation requires additional profiles.
- Attribution and the separate terms for the derived Ouro sample are in [NOTICE](../NOTICE). The source export excludes prebuilt engines and weights. The offline installer includes compiled ServeFold CPU programs. External engines and optional readers such as PyArrow are separate dependencies.

## Interpreting results

The V24 controller descends from V24-dev.21 (source archive SHA-256 `963301bafd70273fabc3a906589aec4f0fc8cf848fcf445a0bd6f50827559027`), based on V23-dev.21. The V22-dev.28 input archive had SHA-256 `f0136b8c08898c05271fa8be82d21248dcdc4185794f693b31b8713d564075d4`. Cite the current Git commit for replications. Keep the original archive labels when referring to recorded observations. The [dynamic scheduling guide](support24.md) distinguishes simulated clocks, recorded measurements and optional external comparisons.

A small example of a model error is provided with the decoding fixtures.

```sh
"$S" speculate select "$P/examples/f22/spec-model.json" "$P/examples/f22/trap5.json" --out forecast.json
"$S" speculate judge forecast.json "$P/examples/f22/spec-labels.json"
```

The model predicted five passing requests. Three met the recorded limits. The second command reads stored outcomes. It does not launch inference. For broader context, see [prediction scope](holdout22.md) and the [statistical contract](metrics22.md).
