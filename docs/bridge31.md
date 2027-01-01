# One workload, two service models · 同一请求图的两种服务模型

Use `servefold audit bridge` to prepare inputs for [live24](live24.md) and [scripted replay](replay-v30.md). Run each model independently. The offline report follows releases, first tokens and completions by original request, including multi-parent joins. Times are integer ns in the two chosen virtual pricing models. A timing difference measures the effect of the two setups together. For scheduler equivalence on a single replay input use `audit compare`.

## Run a four-request fork and join

Use Linux, Python 3.12 and a full ServeFold tree. The two bridge commands need only the shipped Python sources and the standard library. The two simulation commands also need live24 and Fast. This example uses no GPU, vLLM, model weights or network. Use new output paths on every run.

From the source root, if the binaries have not been built yet, run `make bin/live24` and `bash modules/replay/sf29/fast/build.sh`. Set `P=$PWD` and `S="$P/servefold"`. For a full installation set `P="$prefix/libexec/servefold"` and `S="$prefix/bin/servefold"` instead. The following commands can then be issued from a writable work directory.

```bash
m="$P/modules/replay/examples"
"$S" audit bridge prepare "$m/turns.json" --settings "$m/bridge/live-settings.json" --out both
"$S" live24 --config both/live.json --out pd
"$S" audit run both/replay.json --backend fast --fast-target 0.31.0 --audit --out one.json
"$S" audit bridge report both --live pd --replay one.json --out report.json
```

The original script `plan → {catalog, stock} → answer` carries known output tokens into later prompts. The new live24 input retains the completion edges. In each run, `answer` must be released at the later of `catalog.finish + 10 ms` and `stock.finish + 5 ms`. Check `rows[3].live.binding_parents` and `rows[3].replay.binding_parents` for the actual limiting parents. The configuration in [live-settings.json](../modules/replay/examples/bridge/live-settings.json) charges separate P and D batches and KV transfers. The script charges 5 ms per work step. They can release descendants at different times.

## Start with a live24 intervention

The historical [parents.json](../examples/live24/parents.json) directs `right` to P0. Only live24 implements this routing operation. Replay gets the same workload on a single instance. The input contains lengths and prefix labels, so you must explicitly authorize synthetic tokens. Keep both original ID types and labels in the prepared directory.

```bash
"$S" audit bridge prepare "$P/examples/live24/parents.json" --synthetic \
  --settings "$m/bridge/replay-settings.json" --out parents
"$S" live24 --config parents/live.json --out parents-pd
"$S" audit run parents/replay.json --backend fast --fast-target 0.31.0 --audit --out parents-one.json
"$S" audit bridge report parents --live parents-pd --replay parents-one.json --out parents-report.json
```

In [replay-settings.json](../modules/replay/examples/bridge/replay-settings.json) each step costs 8 ns. The three outputs of `left` take at least 24 ns, then its edge adds 2 ns. That lower bound of 26 ns already dominates the 5 ns absolute floor on `join`. The bridge saves this proof in `parents/bridge.json`. If you change the clock or workload, prepare a fresh pair.

## Rescore without rerunning either engine

```bash
"$S" audit bridge report parents --live parents-pd --replay parents-one.json \
  --limits-ns 8 24 --out parents-strict.json
```

`joint_slo` retains the live24 input's original limits and both pass counts. `recheck` scores both runs independently against the new TTFT and end-to-end limits in ns, inclusive. Each decision names the exceeded limits. The optional recheck also works when the original graph had no SLO.

The 0.7.0 example with Fast targeting 0.31.0 and plain live24 yields these virtual times. Check the two arms directly in `parents-strict.json`.

| Request | live24 arrival / first / finish (ns) | Replay arrival / first / finish (ns) |
|---|---:|---:|
| left | 0 / 8 / 28 | 0 / 8 / 24 |
| right | 0 / 16 / 28 | 0 / 8 / 16 |
| join | 30 / 46 / 58 | 26 / 34 / 42 |

The original 64 / 96 ns limits admit all three on both paths. At 8 / 24 ns all three pass on replay and none pass on live24. The finish of `join` shifts by 16 ns. A 4 ns shift comes from its parents and the remaining 12 ns comes after release. Both paths use synthetic prices.

## 如何读逐人报告

1. `prepare` 写出两个可直接执行的输入和一份 `bridge.json`。源侧 JSON 内容保留，另一侧只读独立的部署或回放设置。设置中不能带 `requests` 或 `links`。保留整目录，单独的 live24 图无法还原原始词或混合类型 ID。
2. `report` 核对两份输入摘要、live24 公共入口的 `receipt24.json` 所列文件及配置，以及单端 `sf29/v2` 回执中的输入摘要、配置、词序列和时刻。使用 `audit run` 的输出。批次、三臂干预对照与 `audit compare` 的总表不能直接传给它。原件缺失、错配或存在未成功节点时返回 2。观察到两端时刻不同仍能正常写出报告。
3. `rows` 按输入行号排列。看 `live_id`、`replay_id` 与 `live.dispatch_id` 区分逻辑身份、脚本身份与派发次序。若脚本存在整数或空字符串 ID，全部映射为 `r0`、`r1` 等，整数 7 和字符串 "7" 仍为两个请求。这种重编号不能与按名称指定的 live24 override 同用。
4. `first_changed` 是按输入顺序第一个时刻变化的请求，`release_changes` 只列到达改变的行。两边逐一按自己的父完成和边延迟核对到达。首词延迟 `ttft_ns` 和总延迟 `e2e_ns` 都从各自逻辑到达算起。回放另记轮边界实际提交时间 `submitted_ns`。差值 `replay_minus_live` 为回放减 live24。用完成时刻差减到达时刻差，可区分父节点影响和到达后的耗时变化。
5. 给 live24 设置 `slo.ttft_ns` 和 `slo.e2e_ns` 后，两条路径按同一标准逐人计数。仅当两项都小于等于时限才通过。`joint_slo` 列总人数、两端通过人数和改变结论的行，逐人的 `missed` 指出超限项。没有时限时该项为 null。live24 的资源排空时间 `drain_ns` 与最后一个逻辑请求完成时间分列。

## 首词绝对时刻与首词延迟可能指向相反的结论

另一个可复核例子来自 [coalesce.json](../examples/live24/coalesce.json)。它给三个请求提供同批预填共享，c 完成后释放 child。以下只改变离线评分的时限。

```bash
"$S" audit bridge prepare "$P/examples/live24/coalesce.json" --synthetic \
  --settings "$m/bridge/replay-settings.json" --out shared
"$S" live24 --config shared/live.json --implementation fast --out shared-pd
"$S" audit run shared/replay.json --backend fast --fast-target 0.31.0 --audit --out shared-one.json
"$S" audit bridge report shared --live shared-pd --replay shared-one.json \
  --limits-ns 5 10 --out shared-report.json
```

此例的 `--implementation fast` 使用 live24-fast，源码安装还需要 `make bin/live24-fast`。单实例 `--backend fast` 使用另一个独立内核。查看 `rows[3]` 和 `recheck.decisions[3]`。子请求在单实例中从 16 ns 等到 24 ns，在分离部署中从 33 ns 等到 34 ns。按绝对时刻看，单实例首词早 10 ns。按该请求自己的到达计时，分离部署首词只等 1 ns，完成用 7 ns，单实例分别为 8 和 16 ns。原双时限下两边均为 4/4。改用 5 和 10 ns 后，分离部署仅 child 通过，单实例无人通过。

## 精确保留的范围

| 负载信息 | 转换规则 |
|---|---|
| 请求和时间 | 按原顺序保留提示、输出长度及根节点到达。父必须在子之前，拒绝可能改变同刻顺序的重排。每条父边的整数延迟保留，依赖项在目标引擎内重新释放。 |
| 完成下界 | 回放子节点不支持单独设置绝对下界。从根开始，按父节点最早完成加对应延迟取最大值。每个输出至少需要一个工作轮，单轮下界为 step_ns 或 linear 的 base_ns。只有不高于所证下界的子节点 floor_ns 才可在目标侧省去。 |
| 脚本到 live24 | 每个完整 16 词提示片段按内容分配标签，完整祖先链决定共享。仅支持 key_pages=1。剩余尾部和生成过程在 live24 中按其自身规则处理。脚本原件保留真实词号。 |
| live24 到脚本 | `--synthetic` 只生成可复用的合成编号。键类型与顺序区分，成组前缀按 key_pages 展开。未标明部分和生成部分合用按行专属的标记，跨越提示尾部时也不制造跨请求的整页命中。 |
| 模型差异 | live24 的 16 词页与 Fast 的 32/64 词页粒度不同。提示分组相同不保证实际缓存命中相同。输出回流、抢占、网络、P/D 选择、首词归属与计价各自生效，不能从结果差直接归因到单个策略。 |

跨层转换只接纳单次完成驱动的图。工具、超时、模型重试、撤销、可能生效的子到达下界、外置 pricing、compare 多臂和非零请求优先级会被拒绝。需要工具和失败分支时直接运行 `live24`。需要优先级或版本诊断时保留原脚本走 `audit run` 或 `audit upgrade`。
