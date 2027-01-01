# ServeFold 0.7.0 support matrix

The distribution contains several CPU models. The command determines how arrivals, time and resources are interpreted. Use `servefold example --list` and `servefold catalog --json` to discover inputs and commands. Use `servefold doctor` to inspect prerequisites. File and package checks do not establish behavior on a new model.

## Which model should I use?

| Task | Command after installation | Input and boundary |
|---|---|---|
| Investigate one vLLM scheduler upgrade | [audit upgrade](upgrade31.md) | Scripted prompt and output token IDs, explicit scheduler targets, virtual clock. Verification is optional and reported separately per side. |
| Run one scripted service | [audit run](replay-v30.md) | One synchronous instance, FCFS or priority, P32 or P64 Fast, supplied output tokens. Scripted dependencies can release children on completion. |
| Diagnose a mismatch | [audit compare / diff / port](../modules/replay/PORTABILITY.md) | Compare observations on matching inputs. An absent field or unsupported run supplies no evidence of equality. `diff` and `port` read stored receipts. |
| Explore a capacity grid | [audit scan](../modules/replay/README.md) | With Fast, `--verify none` yields only a nomination. A direct native run or native fallback during screening can already supply a verified result. `winner` checks the nominee. Full confirmation requires a matching reference and complete choices. |
| Reuse a baseline | [audit intervals](../modules/replay/PORTABILITY.md#local-prefill-intervals) · [audit history](history31.md) | The interval command needs cold a772dcc2 at interval 1. Repricing needs trusted, fully observed steps. Respect abstentions and rerun instructions. |
| Change tool queues, dependencies, communication or retries | [live24](live24.md) · [batch24 and study24](study24.md) | Disaggregated P/D simulation, dynamic request graph, P16 page identities and the service clock defined by the configuration. |
| Compare one input across models | [audit bridge](bridge31.md) | Carry representable identities and dependency structure between models. Read the conversion record for synthetic data and limits. The two models can give different times. |
| Route work or move a cache in a pool | [j1 and j2](start-zh.md) · [placement](workflows22.md) | Historical replica and communication models. Scheduler-specific vLLM verification belongs to scripted replay. |
| Use a historical study | [run, research, search, compare, replay](workflows22.md) | Historical CSV, KVT1 and plan schemas retain their meanings. Load only trusted studies and plugins. |

## Scheduler targets

| Fast target | Matching control | Distinguishing rule |
|---|---|---|
| `0.30.0` | vLLM 0.30.0+cpu with script executor | A lone request can still hit the long-prefill limit. |
| `0.31.0` | vLLM 0.31.0+cpu with script executor | The sole request can be exempt from the limit. |
| `e14cdc39` | Pinned earlier simulation PR tree | No local prefill gate in this single-instance profile. |
| `a772dcc2` (default) | Pinned later simulation PR tree | A local interval can defer prefill when decoders are active. |

Both PR revisions use a matching CPU extension from the 0.31.0 distribution. The two wheel targets use the installed release's control logic and a separate scripted executor. See [environment setup](../modules/replay/ENVIRONMENT.md). No model weights or vLLM wheels ship with ServeFold. The Fast implementation build can be identical across two targets. Use the target and actual reference revision in the receipt.

Use `release` for the CPU wheel reference. `release-step` can coalesce scheduling while preserving stepwise frontend calls. `release-depth` can also coalesce frontend delivery while retaining virtual token times. Use `native` for the pinned PR reference, with `depth` or `hybrid` to request native acceleration. Check `covered_steps`, `schedule_calls` and fallback. Zero skipped steps can be a correct run.

## Interpret decisions

- `audit upgrade` can report a difference and exit successfully. It is a diagnostic. Use `--fail-on-regression` to reject newly missed limits. An absent native check remains unverified.
- `audit scan` reports `nomination` from screening and `recommendation` from reference decisions. Inspect `status`, `screen_complete`, `native_complete`, `target` and `verification_backend`. The scan digest includes the target. A mismatched PR cannot confirm the selected scheduler.
- A correct model trace can yield inaccurate hardware latency. A clock calibrated on a different execution stack or workload needs a separate holdout. The bundled examples are demonstrations. The simulated quantities do not measure inference on the user's hardware.
- The full tree is installed at `PREFIX/libexec/servefold`. Use `PREFIX/bin/servefold` and `PREFIX/bin/python` after installation. The full SDK exposes `servefold` for historical workloads and `sf29` for scripted replay. The replay-only Python project under modules/replay does not install the service tree. Use the full distribution for bridge and historical commands.

## Prepare a contribution

See [release checks](validation31.md), [contributing](../CONTRIBUTING.md), [licensing](../LICENSE) and [attribution](../NOTICE). Historical numbered documents describe the model used in those experiments. The distribution version is visible in `servefold --version`.
