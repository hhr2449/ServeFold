# Diagnose a scheduler upgrade

Use `servefold audit upgrade` to run one script under two scheduler targets and inspect the first observable change. The command runs the bundled Fast engine once per target. Add `--verify` to check either prediction or both against the corresponding vLLM control paths.

## Quick start

From a source checkout or an unpacked distribution with Fast built, run the following command. With an installed launcher, use `servefold example upgrade --out solo.json` first, then substitute `servefold` and `solo.json` in the command.

```bash
./servefold audit upgrade modules/replay/examples/upgrade/solo.json \
  --from 0.30.0 --to 0.31.0 --ttft-ms 7 --out upgrade-demo
```

Open `upgrade-demo/report.html` locally. No server or external assets are needed. The terminal also prints one JSON object with a headline, both targets, the first difference, new misses, verification states and the path to the report.

In [solo.json](../modules/replay/examples/upgrade/solo.json), a single request named `"first"` has 12 prompt positions and a cap of 4. The 0.30.0 rule grants 4 positions at time zero. The 0.31.0 rule exempts the sole request and grants 12. With five milliseconds per step, the expected time to first token (TTFT) changes from 15 to 5 ms. A 7 ms limit distinguishes them.

The [second example](../modules/replay/examples/upgrade/cadence.json) isolates the single-instance prefill gate. A decoder is active when `"follow-up"` arrives at 5 ms. The requested interval is 4 on both sides. The earlier PR can admit the request at 5 ms. The later PR is expected to defer admission until 20 ms. With five milliseconds per step, its TTFT changes from 5 to 20 ms.

```bash
./servefold audit upgrade modules/replay/examples/upgrade/cadence.json \
  --from e14cdc39 --to a772dcc2 --ttft-ms 10 --out upgrade-pr
```

## Read the result

- The arrows point from `--from` to `--to`. The headline identifies the first change that can be attributed to a request. The report preserves an earlier aggregate event separately, when present. Grant positions are counted from one within each step. Numeric ID `2` stays distinct from string ID `"2"`.
- Read the execution target on each side. Both Fast receipts can have the same engine build while using different scheduler rules. Equal observations apply to this input and these fields. They do not certify all workloads.
- Release, admission, first token and completion are absolute simulation times. TTFT and end-to-end latency (E2E) subtract each request’s own release time, including releases driven by upstream completions. The same linked script can produce different release times.
- `--ttft-ms` and `--e2e-ms` accept nonnegative decimal milliseconds with up to six fractional digits. Equality meets the limit. A request that now violates both limits counts once in `new_misses`. Recoveries do not cancel new misses. `--fail-on-regression` turns any new miss into exit code 1.
- The SLO table describes Fast predictions. For each requested check, inspect its status and any first disagreement with the reference. If both references ran with matching identities, their direct comparison appears separately. The raw receipts contain the complete token timeline, admission hits, withdrawals, victims and page counts.

## Verify the exact versions

References run sequentially in fresh processes. Fast-only mode requires neither vLLM nor model weights. Each requested reference requires an existing matching CPU environment. The command performs no downloads.

|Target|Control used for verification|Single-instance behavior|
|---|---|---|
|0.30.0|0.30.0+cpu release wheel with scripted executor|Cap also applies to a single request|
|0.31.0|0.31.0+cpu release wheel with scripted executor|Sole request exempt|
|e14cdc39|Pinned PR revision with simulated worker|Sole request exempt, effective interval 1|
|a772dcc2|Pinned PR revision with simulated worker|Sole request exempt, local interval enabled|

Both release targets use effective interval 1. The release path checks package metadata, the imported path and pinned source files. It uses the wheel’s control components with scripted outputs and external integer timing. The PR path uses the actual simulated worker and virtual clock. It checks the full pinned revision and dependencies. Neither path performs a model forward pass.

Set the variables below to the relevant Python executables. The PR roots must contain `vllm/` from the corresponding pinned trees and their compatible CPU extensions. Run a verification command instead of the corresponding Fast-only example if you want both in a single pass.

```bash
./servefold audit upgrade modules/replay/examples/upgrade/solo.json \
  --from 0.30.0 --to 0.31.0 --ttft-ms 7 --verify both \
  --from-python "$WHEEL030_PYTHON" --to-python "$WHEEL031_PYTHON" --out wheel-check

./servefold audit upgrade modules/replay/examples/upgrade/cadence.json \
  --from e14cdc39 --to a772dcc2 --ttft-ms 10 --verify both \
  --from-python "$PR_PYTHON" --to-python "$PR_PYTHON" \
  --from-src "$PR_E14_ROOT" --to-src "$PR_A772_ROOT" --out pr-check
```

For one side use `--verify from` or `--verify to` and supply options only for that side. With no explicit interpreter, a wheel check uses `SF29_RELEASE_PYTHON` if set, otherwise the launcher interpreter. A PR check uses the launcher interpreter and can read its source root from `SF29_VLLM_SRC`. The two PR checks can share an interpreter executable because they load their modules in separate processes. Use distinct source roots.

A side receives `verified` only after the requested version has actually run and the full observation comparison returns `equal`. A skipped side remains `not_requested`. The top-level `verified` flag requires both checks. If a reference is unavailable, look at the explanation and its log, if present. The Fast results and the other side’s check remain available.

## Files and exit codes

Use a new output directory. The command saves a normalized JSON copy of the input as `case.json`, `from.fast.json`, `to.fast.json`, `report.json` and `report.html`. Requested checks can add `from.reference.json`, `to.reference.json` and side-specific logs. Keep the directory together when moving a report. Raw receipts and logs may contain request contents and local paths.

- 0 means a complete comparison, including an expected difference between targets.
- 1 means a requested verification failed, the comparison was incomplete or an enabled SLO gate failed.
- 2 means an invalid invocation, unavailable Fast engine, invalid input or execution error. Existing output directories are never overwritten.

## 中文速读

先用 `servefold example upgrade --out solo.json` 导出示例，再用 `servefold audit upgrade solo.json --from 0.30.0 --to 0.31.0 --ttft-ms 7 --out upgrade-demo`。打开输出目录的 `report.html`，先看首差的请求编号和时间，再看逐人首词等待与是否超时。等待时间从该请求实际释放时刻算起。

默认两侧只执行 Fast。需要真实核实就加 `--verify from`、`--verify to` 或 `--verify both`，按上面的示例指定各自的解释器和 PR 源目录。两侧原生均核对通过时，报告顶层的 `verified` 才为真。升级前后的结果可以不同，同时两侧预测也都能得到各自原生版本的支持。
