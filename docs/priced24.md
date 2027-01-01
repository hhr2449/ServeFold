# 用历史设备分项估算一个 PD 窗口

安装完成后在安装目录的上一级运行，输出用新目录。

```bash
S="$PWD/sf/bin/servefold"
F="$PWD/sf/libexec/servefold/examples/f24"
"$S" live24 --config "$F/priced.json" --out priced
"$S" inspect24 priced --verify
cat priced/pricing.json priced/charges.csv
sf/bin/python -IB "$PWD/sf/libexec/servefold/python/ledger24.py" "$F/priced.json" priced
```

同一命令换成 `duplicate.json` 会拒绝再次手填 D 首轮费，换成 `mismatch.json` 会拒绝将 D 首词表给 P 首词。可复制整个 f24 目录后编辑，profile 和 target 相对输入文件查找。只接受路径形式的 live24 单臂。改 target 的设备、引擎、TP、页面或上下文会报告差异。输入配置的摘要按解析后 JSON 计算，profile 与 target 按文件字节计算。结果下的 config.json 是已解析的可重放时钟，pricing.json 保留原报价请求、历史档案摘要、采样来源、适用域和计费分工。

价格只设置时钟。用户选择接收、确认、路由、SLO、工具和取消。模型重试会重用同一模板的私有页，可能超出标定宽度，拒绝自动定价。工具重试不受此限制。设备观测来自 1P1D、双 4090、Qwen3-8B、vLLM 0.31.0 的预制 KV 分段记录。没有在线 P→D 联合实测。此处必须显式选择 component_estimate，不能用来断言在线选型收益。详见 [设备表](device24.md)。

## 如何核账

ledger24.py 先检查同一次 CLI 或 SDK 留下的回执，重读原输入及其两个来源并核对解析结果，再逐物理请求列出 P、准备、载荷、D 首轮与后续。service_ns 按已启动的资源工作求和，多个请求可并行。成功请求的 model_ns 等于 service_ns 加 wire_wait_ns、ack_wait_ns、other_wait_ns，不计外部工具。source_hold_ns 是 D 确认后 P 仍占页的时长，可与 D 计算重叠，不能再加到模型时钟。取消时看 paid_rounds、visible 和 drain_ns。未发出的业务节点没有物理账单。

示例不插值，P 输入 370，其中完整 KV 368，后缀 2，D 产生 4 个词。P 为一次实测，D 分项来自 15 条的各自中位数。首词和末词为分项相加的隔离估计。

|计费方|样例 ns|核查依据|
|---|---:|---|
|P|196166075|prefill|
|发送准备|97587657|tail + pack + 传输整除余数 20|
|链路|18665088|每页 777712 × 24。remote.ns 已移除 transfer|
|D 第一轮|152552999|核验、发布、注册、首词及后续整除余数 2|
|D 后三轮|70837671|每轮 23612557|
|末词后释放|29530|列示，排除在末词时钟外|

首词为 464971819 ns，末词为 535809490 ns。D 基础价每轮都收，首轮只补 128940442 ns 差额。charges.csv 的 compute_ns 按已授予的物理批核对，首轮看 outputs=0，即使执行中取消也已占用该批。取消、重试、并发、等待和工具可改变窗口，不能将此表乘请求数推算窗口耗时。wire 的排队与服务分开，原包是 23 页加文件头，原生调度给含后缀的请求 24 页，按相同孤立总传输时间分摊，不能直接拿来预测另一种链路或包布局。

## 配置限制

计费由 pricing 单独提供。P 和 D 的手工时间两列填 0，wire 只填 page_bytes、可选 policy。单 P 单 D，批宽 1，288 页，P 预算及分块长度 768，所有请求同长，完整 KV 宽度为 368 至 544 中的 16 倍数，附加 2 个后缀位置；锚点之间逐分项线性插值。冷请求不填 keys。其他宽度、跨设备、跨角色、多跳、迁移、同批合并均无报价。

## P 驻留如何改变选择

使用 key_pages 时，每个标签代表指定数量的完整页。报价表覆盖从全部未命中到全部命中之间每一个可能的实算宽度。observability=requests 可用 ledger24 做相同分项核对，依据 attempts.csv、charges.csv 与 drain.csv。传输中取消且双方都能延迟确认时，若 D 没有发布，按单 D 实付批次推导确认。只在收齐严格落在已启动的 D 批内部时推迟至计算结束。每次派发的 D 等待与 P 额外持页之和是 received_to_unlock_ns，所有派发分别与 drain 的两列总额对齐。

```bash
"$S" live24 --config "$F/grouped.json" --out small --implementation fast
sf/bin/python -IB "$PWD/sf/libexec/servefold/python/ledger24.py" "$F/grouped.json" small
```

这个示例与下方 reuse.json 的物理输入相同，一个标签代替 11 个标签。按人结果无须读取完整帧。

```bash
"$S" live24 --config "$F/reuse.json" --out warm
cat warm/prefill.csv warm/charges.csv warm/acknowledged.csv warm/logical.csv
```

两个 546 位置的请求共享 11 页。把同目录副本的 pricing.reuse 从 proportional 依次改成 flat 或 cold_at_remaining，另对照 d_reservation 取 pages。选择顺序为先满足两人首词 900 ms 和端到端 1100 ms，再少发页。存在并列时保留并列。

|reuse|P 的实算位置报价|
|---|---|
|proportional|按实算位置占完整提示的比例乘冷启动费，四舍五入到 ns|
|flat|仍按完整提示收费|
|cold_at_remaining|按同等实算宽度的另一条冷请求报价|

三种都是条件假设。示例冷请求 546 与 370 位置的 P 只有各一个采样，分别为 175995365 与 196166075 ns。没有热页观测能决定选哪一种。实算位置按 grants 确定，p_quote_ns 覆盖 P 的基础费。P 命中不直接减 D 的传输，只有 D 预留时的实际少发页会省按页开销，打包准备和 D 整体费用固定。复用必须显式选择假设，所有可能实算宽度均需有表。pricing.json 中 isolated_ns 是冷请求参考，执行中查 charges.csv 与 commands.csv。

## 一次测量该看什么

```bash
P="$PWD/sf/libexec/servefold"
sf/bin/python -IB "$P/python/boundary24.py" "$F/reuse.json" "$F/samples.json" --warm-ns 119264258 196166075
```

可选参数是 Y 热态 P 计算费的闭区间，单位 ns。省略时按输入的 reuse 假设取一个点。工具重新拟合表并核对来源。只支持示例形状的双请求、同前缀、同时到达、FIFO、P 已启用驻留，比较 pages 和 step。X 和 Y 各从同宽历史记录中取一整条 D 分项，允许组合，P 冷价固定。15 条记录仍只有 15 条，交叉组合用来推导条件范围。

设 U 是 Y 的 P 计算时长，Q 是 X 从 P 算完到 D 收齐的时长。先验证每对分项都满足以下条件。X 自己达标。按页接收可让 Y 在 X 末词前收齐，按步提前预留也能做到。早收齐时 Y 达标，若到 X 末词才预留则 Y 超时。条件不成立时该简化判断拒绝给出选型。

- U ≤ Q 时，按页遇到尚未发布的共享键会等待，按步受接收槽限制。X 收齐发布时两者均可预留 Y，均命中 11 页。
- U > Q 时，按步错过接收机会，等 X 完成才预留。按页达标。

示例 15 条旧记录的 Q 在 165041732 至 206101855 ns。U 的上界不超过最小 Q 时可用 step。U 下界大于最大 Q 时应排除 step。区间跨越时，若可自由选择，取按页即可，无须补测。若必须部署 step，最有信息量的是在同一个窗口测量 Y 的 P 完成与 X 的 D 收齐之差。两者的时间戳误差上界相加若仍小于这个差的绝对值，就能判定先后。

以上为默认 inflight_kv=wait。显式选择 repeat 后，若 U < Q，pages 会重发尚未发布的 11 页，step 等 X 发布后只发剩余页。U = Q 时两者同价。U > Q 时仍是 step 可能错过门限。按页在上述区间内能确保两人达标，但某些时钟下会多发页。如果 universal_optima 为空，说明找不到对全部时钟都既达标又最少传页的固定策略。此时 safety_first 优先全员达标。操作见 [实测导入](capture24.md)。
