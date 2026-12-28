# Public source and offline installation

The source snapshot is based on the V22-dev.28 integration export. Its original source tar had SHA-256 `f0136b8c08898c05271fa8be82d21248dcdc4185794f693b31b8713d564075d4`. That identifier describes the original input to this export. Cite the Git commit for this distribution.

## Build the installer

Use Linux x86-64 with Git, coreutils, GNU Make, GCC and G++ supporting C++20, Python 3.10+ with venv, and SQLite 3.15+. The integrated package was built with GCC 13 on Ubuntu. Use the Linux filesystem on WSL. The following commands start in a clean checkout and build in a new directory so previous local outputs cannot become package inputs.

```sh
set -eu
REV=$(git rev-parse HEAD)
WORK=$(mktemp -d)
mkdir "$WORK/src"
git archive --format=tar "$REV" | tar -xf - -C "$WORK/src"
cd "$WORK/src"
python3 -I -B packaging/build.py "$WORK/ServeFold.pyz" --pages --jobs 2 --source "$REV"
cd "$WORK"
python3 -I ServeFold.pyz sf
python3 -I ServeFold.pyz sf --check
S=$PWD/sf/bin/servefold
P=$PWD/sf/libexec/servefold
"$S" --version
"$S" research --help
```

A local install includes its own Python environment, native programs, SDK, examples and selected documentation. The installed binaries need compatible runtime libraries. The installer loads trusted application code. Inspect third-party policy files before running them.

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
- Attribution and the separate terms for the derived Ouro sample are in [NOTICE](../NOTICE). No third-party engines, model weights, private traces, server logs or prebuilt executables are distributed.

## Interpreting results

The original integrated installer was exercised on Linux with synthetic and selected public workloads, including an independent three-window walkthrough. The first study in the [README](../README.md) uses results from that integration. The public export has not undergone a separate build or hardware qualification. Archived values in the examples are identified as simulated or measured.

A small example of a model error is provided with the decoding fixtures.

```sh
"$S" speculate select "$P/examples/f22/spec-model.json" "$P/examples/f22/trap5.json" --out forecast.json
"$S" speculate judge forecast.json "$P/examples/f22/spec-labels.json"
```

The model predicted five passing requests. Three met the recorded limits. The second command reads stored outcomes. It does not launch inference. For broader context, see [prediction scope](holdout22.md) and the [statistical contract](metrics22.md).
