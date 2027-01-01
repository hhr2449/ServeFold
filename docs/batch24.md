# batch24 · 一份工作流比较多种部署和干预

在安装目录外使用 [五候选示例](../examples/live24/batch.json)。每个候选都执行独立的原生事件循环。

```bash
S="$PWD/sf/bin/servefold"
P="$PWD/sf/libexec/servefold"
"$S" batch24 --config "$P/examples/live24/batch.json" --out scan --implementation fast
"$S" inspect24 scan --verify
"$S" inspect24 scan/arms/move --id join
cat scan/comparison.csv
```

Python 入口为 `servefold.batch24(plan, out, implementation="fast")`，plan 可为 UTF-8 JSON 路径或只含 JSON 值的字典。单次 `servefold.live24(config, out)` 同样接受字典。工作流定义见 [live24](live24.md)。

## 计划

- schema 取 ServeFold.batch24/1。base 是完整可执行的 ServeFold.live24/1 对象。省去 compare、override 和 pricing。
- candidates 按数组次序执行。name 长 1 至 255 个 ASCII 字符，用字母或数字开头，可追加字母、数字、下划线和连字符，忽略大小写后仍须唯一，避开 Windows 设备名。
- set 为该臂对 base 的顶层替换。改 p、d、wire 时都传整个数组或对象。每臂可有一次 override，按原始字符串 id 和模型尝试号定位。schema、source、requests 固定。需要另一张图时另起计划。外部价格文件 pricing 只支持单臂文件入口。
- freeze_from 指定前面某个动态臂。只沿用该臂的初次逻辑到达，工具、超时、重试及资源竞争仍在新臂内执行。为保留模板身份，去掉所有 parents，按原行写 floor_ns。参照臂失败或含未释放请求时，这个冻结臂会失败。
- against 指定比较对象，可以是此前任一臂。第一臂没有对照，后续默认和第一臂比。对照失败不阻止运行。compared=false 时无有效差值。freeze_from 和 against 只决定时钟输入和对照，不会继承所指臂的参数。示例的 frozen 因此再次写出改派动作。

## 读档

从 i16 起，策略和推进配置可在选臂结果的 settings 中按名字查看。候选只覆盖自己写入的字段。例如希望只比较在途策略时，应在 base 中固定 host_pages 为 0，并在 set 中写 inflight_kv。见 [在途前缀](live24.md)。

批量逐人档在 requests.cfg 写 2 时，各臂共用批次根目录的 requests.kvt。保留整批目录结构即可复制或搬移。拿出单臂 config.json 也可以直接用 live24 重跑，程序会重新生成该臂的 KVT。单臂、full 和 compact 保留本地 KVT。候选间只共用工作流输入，每一臂都重新检查容量和指定 D，并启动独立的原生执行。冻结候选重新计算初次到达、去掉父边和边延迟。

summary.json 的 arms 按 name 查。first_dispatch_difference 按实际派发次序，含重试，比较逻辑身份、尝试、到达、提案及实际 P。尾部一侧无事件时该侧为 null。相同派发下 D 计费、链路和终结仍可能不同。comparison.csv 按原逻辑 ID 写候选和参照的初次到达、末次尝试、首末时刻、归属和达标。冻结臂还会按原图重查父约束。看 changed_slo 时要确保各臂使用相同的门限。

first_milestone_difference 另比较各次尝试的 P 准入、D 选择、D 预留、源解锁、实际首词、模型终结和每人的逻辑终结。按原字符串 ID 和尝试号匹配。某一侧缺事件时为 null。time_ns 取两侧不同记录的较早时刻。若多项同刻变化只列一项，优先派发。value 对准入和解锁为 P 编号，对选择和预留为 D 编号，对终结为结果。检查更早的内部页或链路差异时看各臂原始表。

[重试例](../examples/live24/retry-scan.json) 的 R 在两臂都于 17 ns 发出第一次首词。ontime 在 27 ns 释放 K，retry 在 28 ns 超时重试。首个差异在 27 ns。retry 臂逻辑 TTFT 仍按成功尝试计为 29 ns。

比较两次都实际完成解码的同一尝试时，首差也检查 decode，即在 D 首次开算的时刻与 D 编号。例如[就绪排队例](../examples/live24/order.json)在第一个 D 槽释放时就可能改变下一个人，无须等到交付首词才知道分歧。只有一侧解码或有物理撤销时，仍按原有派发、准入、解锁、首词和终态等事件比较。

示例中 move 把 worker 改到 P0，消除一次工具重试，达标 2 → 3。frozen 与 move 的首个不同派发是物理号 2。move 在 8 ns 派发 join，frozen 则在 9 ns 派发 background。两臂的 join 分别在 20 和 23 ns 完成。alternate 改派另一个人，resident 按实际驻留报告派发。

[逐轮报价例](../examples/live24/prices.json) 中 cold 和 hot 的 b 都在 31 ns 到达。hot 算 1 个位置，在 34 ns 选择 D，cold 算 33 个位置，要到 43 ns 才选择 D。第一个发生变化的派发是更晚的 c。固定 c 在原来的 58 ns 到达时，排空从 73 推迟到 82 ns。

计划结构、公共输入和引用关系在写出前检查。单臂参数冲突或原生执行失败记录在 arms/名称/failure.json，批次返回 partial，CLI 此时退出 1。成功臂各有 config.json、summary.json、receipt24.json 和逐项原始表。根目录保留计划、公共模板、整体回执和逐人对照。所有臂共用页路径编码与 KVT 模板，单独写入实际的到达、资源、价格和路由参数。各臂均可用本臂的 config.json 再作为普通 live24 输入。
