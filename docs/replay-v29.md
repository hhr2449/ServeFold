# ServeFold V29 replay from Git

Use the [replay module](../modules/replay/) for CPU replay and cross-engine comparisons. The V22 launcher at the repository root remains independent. The version in the replay package is `0.6.0.dev29`. It identifies this module only.

## First run

On Linux x86-64 or WSL, use Python 3.12, Bash, GNU coreutils and a C++20 compiler. Start at the repository root. Git contains source and synthetic examples. Build both Fast executables locally, even if you previously used a binary distribution. The source fingerprint in each binary must match the current checkout.

```bash
cd modules/replay
bash sf29/fast/build.sh
./servefold run examples/demo.json --backend fast --audit --out out/fast.json
./servefold explain out/fast.json --out out/fast.html
```

Open `out/fast.html` locally. Supply a new output path for each invocation. The commands above need no model weights or vLLM. The archive checksum command in the [package guide](../modules/replay/README.md) applies only to an unpacked binary distribution.

## Compare replay paths

Follow the [CPU setup guide](../modules/replay/ENVIRONMENT.md) for the pinned simulator source and CPU wheel. In the same module directory, set `SF29_PYTHON` and `SF29_VLLM_SRC` before running the launcher.

```bash
./servefold doctor
./servefold compare examples/demo.json --backends native hybrid fast release --out out/check.json
./servefold explain out/check.json --out out/check.html
```

The comparison checks the selected observations, including ordered scheduling grants and delivery times in audit mode. A missing path or fallback can leave a comparison incomplete. Exit code 1 covers differences and insufficient evidence. Read the individual checks before interpreting the result. A scripted output sequence and virtual clock support control studies. Hardware calibration requires separate measurements.

## Source history

Both annotated tags preserve the 58 source, configuration, example and documentation files of the corresponding Linux archive under `modules/replay/`. The two prebuilt binaries and their distribution manifest stay outside Git. The archive hashes below identify the original local artifacts.

| Git tag | Scope | SHA-256 of the Linux archive |
|---|---|---|
| `servefold-v29-accepted` | CPU evaluation | `00514fd8ada7daef20bb466db38d64fbdc8caaa8cfeed2b83c7e6a50d84f2b3d` |
| `servefold-v29-r1` | Three documentation fixes | `bb79b5ad4cb9748a3b00bd3ce110452917ded9569345761fc5f748876c08da19` |

The branch subsequently normalized mixed Python line endings and removed whitespace from an empty line in `sim.hpp`. Use the tags to inspect the archived inputs. Rebuild Fast when switching between snapshots because its source check includes header whitespace.

```bash
git diff --stat servefold-v29-accepted servefold-v29-r1 -- modules/replay
git log --oneline -- modules/replay
```
