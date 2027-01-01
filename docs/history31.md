# 旧轨迹换价，何时要重跑？

`./servefold audit history` 能从可信的逐轮回执重算一批价格，也能在 V25 的固定配置下从请求图直接计算。四个命令都只用 Python 标准库。结果中的 `engine_executed: false` 表示本次离线分析没有调用 Fast 或 vLLM。它们给出同步虚拟时钟上的条件结论，不能用作硬件实测或某个上游版本已经核验的依据。

| 命令 | 输入 | 适用条件 |
|---|---|---|
| `reprice` | 原脚本、完整回执、价目 | 只换价格，每轮提交的请求及顺序保持。支持后文的 Fast 和原生 PR 回执 |
| `reprice --serial` | 同上 | 在固定 V25 配置下，额外证明相邻请求不能同时服务。可改变提交轮 |
| `fork` | 请求图、价目 | 固定配置，含完成依赖。每价可有不同服务次序，要求能证明串行 |
| `resident [--frontier]` | 独立请求、价目 | 固定配置，可并发。逐人证明容量和可用前缀，必要时按前缀键求上下界 |
| `gaps` | 独立请求、固定 5 ms 的时钟 | 固定配置，保留潜在共享键、同键副本次序和匿名空闲页的队列位置 |

## 直接复现晚到 1 ns

以下命令在源码根目录运行。使用安装版时，请将 ./servefold 换成安装目录下的 bin/servefold。下面的输入只含合成词。A 先计算 32 个提示位置，之后的生成逐步凑齐第二页。B 能否读到第二页取决于提交的轮次。

```bash
python3 - <<'PY'
import json
config = dict(page_size=32, pages=2048, max_seqs=16, budget=2048, apc=True, full_isl=True)
prices = [
    dict(kind="step", step_ns=5000000),
    dict(kind="linear", base_ns=4926373, prefill_token_ns=19998,
         decode_token_ns=50000, decode_kv_ns=100),
]
a = dict(id="a", arrival_ns=0, prompt_ids=[11]*32, output_ids=[12]*32+[13]*65)
b = dict(id="b", arrival_ns=155000000, prompt_ids=[11]*32+[12]*32+[14]*2047, output_ids=[15])
case = dict(config=config, clock=prices[0], requests=[a,b])
for name, data in [("edge.json", case), ("prices.json", prices),
                   ("changed.json", dict(case, clock=prices[1]))]:
    with open(name, "x") as f:
        json.dump(data, f)
PY

./servefold audit run edge.json --backend fast --audit --out baseline.json
./servefold audit history reprice edge.json --reference baseline.json \
  --prices prices.json --out repriced.json || test "$?" -eq 1
./servefold audit run changed.json --backend fast --audit --out changed-run.json
```

第二条命令有一个价位需要重跑，预期退出 1。第三条命令用原后端对新价实际重跑。只查看 `repriced.json` 时，第二价的 `quotes[1]` 给出 `missing_submission`、`step: 32`、`valid_through_step: 31` 和请求 `b`。它没有 `rows`。下表的第二行来自独立执行新价。

| 价格 | 第 32 轮开始 ns | B 提交轮 | B 命中位置 | B 首词延迟 ns |
|---|---:|---:|---:|---:|
| 5 ms | 155000000 | 32 | 32 | 10000000 |
| 线性 | 154999999 | 33 | 64 | 50901351 |

A 在第 33 轮先得到授予并发布了新页，之后 B 同一轮查缓存才看得到它。最后一个采样词没有后续计算，不能提前算成已缓存的位置。

## 如何读报告

输出 `--out` 是一个新 JSON 文件。输入可为 JSON 或 `.gz` 压缩的 JSON。输出的 `case_sha256`、`prices_sha256` 和 `reference.sha256` 按排序、紧凑、UTF-8 编码的 JSON 值计算。记录目标、实际后端版本和参考来源。请使用可信原件，摘要用来发现错配。

- `quotes` 按价目顺序排列。仅 `certified: true` 的项带有 `rows`，按原请求输入顺序排列。`id` 保留字符串或整数。`arrival_ns` 是实际释放，`submitted_ns` 是轮首入队，`admit_ns` 是首次授予。首词延迟为 `first_ns - arrival_ns`，总延迟为 `finish_ns - arrival_ns`。`hit_tokens`、`admission_hits`、`cumulative_hit_tokens` 分别是首次命中、逐次准入的时间和命中、总命中。另有实际计算量与抢占次数。
- `--serial` 独立输出同顺序的 `serial_quotes`，保留原严格判定。两种都通过时核对逐人结果。优先读严格结果，严格拒绝时仅可用另行通过的串行结果。
- `rerun_prices` 从 1 起列出所有可用判据均未通过的价位。**需要这些价位的实际结果时，必须将原输入的 `clock` 换成对应价格，在同后端、同目标重新执行。** 例如原目标为 Fast 0.30.0，重跑时带 `--backend fast --fast-target 0.30.0`。时间超出允许范围时先修正价格或工作负载。命令不自动切换后端。
- 退出 0 表示每个价位都有证书，1 表示报告已写出且有未证价位，2 表示输入、回执、配置或输出路径错误。

## `reprice` 的有效范围

参考件须由 `audit run --audit` 生成，格式为 `sf29/v2`，与脚本摘要、配置、原始时钟和完整给定输出配套。支持与安装源码相符的 `V30-fast.3` 回执，调度目标可为 `a772dcc2`、`e14cdc39`、`0.31.0` 或 `0.30.0`。也支持源清单及 CPU 版本匹配的 `a772dcc2` 冷启动 `pr:native` 回执。Fast 合并段须保留完整展开的逐轮记录。原生加速、回退、轮包原生、轻量回执和 V25 旧档不进入此判据。脚本须通过公共原生输入校验，包括预算至少 2。价格仅影响同步执行耗时，不支持超时、外部反馈、异步输入、按经过时间改变策略或跨实例迁移。

价目文件是非空 JSON 数组，每项为 `step` 或 `linear` 时钟。`step_ns`、`base_ns` 为正整数，其余费率为非负整数，默认零。线性价每个工作轮收一次基价。若授予前的已算位置小于原提示长度，授予量计入预填 P。其他成员每人计一次解码 D，并按授予后的上下文长度累计 K。重入从此次真实命中的位置继续计费。仅抢占没有实际授予的控制轮耗时为零，撤回的授予不收费。时刻和最坏单轮费用须小于 2²¹ 秒，按整数 ns 计算。

原价复算先核对逐轮授予、重入、交付时刻与收费，再核对所有请求端点。新价各自重建待释放队列。子请求等父齐，按父完成时间加各自延迟取最大值。同轮按释放时间和原输入序号入队，之后再由原策略调度。每轮若提交的有序组不变，确定性单实例调度的授予、抢占、缓存和输出次序均可沿用。连续解码段在提交、准入、首词、完成等事件处分开，段内费用等差递增或不变。若下一释放落在段内，按整数累计费用找到首个能提交的轮首。

`missing_submission` 表示应入队的请求还没到，`extra_submission` 表示额外入队，`submission_order` 表示下一个人变了。`expected_ids` 与 `actual_ids` 按顺序给出旧回执与新价格在首个不符轮次的提交组。即使集合不变，次序翻转也会拒绝。`valid_through_step` 是仍可证明的末轮。拒绝并不能确定实际授予是否改变。

## 固定配置的独立模型

来源为 ServeFold V25 自有的 `sf25.pr` 离线模型和 `sf25.f.clock` 整数计时，适配当前脚本与报告格式。约定提交 `a772dcc2fc59a838d5ec3f3f56b9588aa0929d98` 的单实例同步 FCFS、冷缓存、整提示准入、APC、32 词页、2048 个可用页、预算 2048、16 槽、预填阈值 0 和间隔 1。完整前缀键按词流等价，模型不预测物理页号。价格限固定 5 ms 或线性价，其他常数用 `linear` 只给 `base_ns`。仅 `fork` 与 `resident` 可省略原脚本的 `clock`，每个价位独立从零开始。

```bash
./servefold audit history resident edge.json --prices prices.json --frontier --audit --out resident.json
./servefold audit history gaps edge.json --audit --out gaps.json
```

- `resident` 用独占页数上界检查所有在场请求都能放下。最长可共享前缀必须有证据仍在，无法证明时返回 `unknown_residency`。`--frontier` 对最后释放的同键提供者补查容量上下界，两界仍跨容量时返回 `bracket`。
- `gaps` 维护仍可命中的页及其发布顺序，其他页用空闲队列中的间隔表示。发生需要抢占的分配不足时，`grant_budget` 或 `decode_budget` 给出首个不足轮、申请人和页数。以上两项均要求无依赖边，加 `--audit` 后可用 `sf29.history.resident.expand(quote)` 展开有序授予、时间和计价形状。

以下合成图有一个完成依赖。把常数步价从 50 ns 提高到 90 ns，后继 y 会从外生请求 z 之前改到其后。80 ns 时两人同时到达，`fork` 无法排除共驻，拒绝该价。

```bash
python3 - <<'PY'
import json
case = json.load(open("edge.json"))
case["requests"] = [
    dict(id="a", arrival_ns=0, prompt_ids=[4], output_ids=[6]),
    dict(id="y", arrival_ns=0, prompt_ids=[8]*32+[9], output_ids=[11]),
    dict(id="z", arrival_ns=100, prompt_ids=[8]*32+[10], output_ids=[12]),
]
case["links"] = dict(edges=[dict(parent="a", child="y", lag_ns=20)])
case["clock"] = dict(kind="linear", base_ns=50)
with open("fork.json", "x") as f:
    json.dump(case, f)
with open("fork-prices.json", "x") as f:
    json.dump([dict(kind="linear", base_ns=n) for n in (50,80,90)], f)
PY
./servefold audit history fork fork.json --prices fork-prices.json --out orders.json || test "$?" -eq 1
./servefold audit run fork.json --backend fast --audit --out fork-seed.json
./servefold audit history reprice fork.json --reference fork-seed.json \
  --prices fork-prices.json --serial --out serial.json || test "$?" -eq 1
```

`fork` 以每个价格自己的释放堆选择下一请求，共用相同服务历史的页池转移。只要下一请求可能在前一人末轮开始前或当时提交，就必须证明两人提示所需页数之和扣除最多可共享页后仍超过容量，否则返回 `possible_pair`。`reprice --serial` 还要求参考件每人连续独占服务、无抢占、保持原服务次序。它可以通过同样的共驻排除条件证明等待者提前入队仍不改变授予。
