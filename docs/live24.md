# live24 · 从父节点完成到下一次派发

从安装目录外运行。参数是一个 UTF-8 JSON 文件和一个尚不存在的目录。Python 入口做相同的事并返回 summary.json 的内容。

```bash
S=$PWD/sf/bin/servefold
P=$PWD/sf/libexec/servefold
"$S" live24 --config "$P/examples/live24/feedback.json" --out decision
cat decision/comparison.csv
```

```python
import servefold
result = servefold.live24("sf/libexec/servefold/examples/live24/parents.json", "single")
print(result["completed"], result["drain_ns"])
```

## 先看一个决策

[feedback.json](../examples/live24/feedback.json) 的 worker 原先走 P1，3 ns 提交工具。工具被 owner 占到 6 ns。worker 的 4 ns 超时含排队，7 ns 截断，8 ns 重试，10 ns 成功。只把 worker 改派到 P0，模型晚 1 ns 才结束，工具恰在时限 8 ns 返回，省掉一次重试。两个父节点均满足要求，join 从 10 ns 提前到 8 ns，赶在 9 ns 到达的 background 之前占用共享出口。

|四人合成例|join 派发号|join 到达 / 完成 ns|端到端 ns|全体达标|
|---|---:|---:|---:|---:|
|base · 原策略|3|10 / 23|13|2|
|live · 改派并重算父子关系|2|8 / 20|12|3|
|frozen · 改派且冻结初次到达|3|10 / 23|13|2|

[负对照](../examples/live24/floor.json) 把 join 的绝对下界设为 15 ns。工具仍少重试一次，三个分支中 join 均在 15 ns 到达、26 ns 完成。示例均为合成整数价格。

## 多候选和分段计价

同一输入尝试多个干预或拓扑见 [batch24](batch24.md)。[合成的逐轮报价](../examples/live24/prices.json) 供 batch24 使用。

- d_first_extra_ns 缺省 0。正值要求 first_token="D" 且每个 D 宽度为 1。仅在每个物理请求第一次 D 授予时加收一次，已开始的轮次即使取消也计全价。
- p_prices_ns 的每行是实际授予位置数和整轮 ns，均为正整数，位置数严格递增且不超过 65536。仅限一个宽度为 1 的 P，整条提示必须能在一轮内完成。P 行仍须合法。原生按扣除复用后的实算位置精确查表，整轮价格覆盖 P 的启动与位置价，缺价时该臂失败。
- 任一项启用时写 charges.csv。按批号核对启动、实际位置、P 整轮报价、D 首轮附价之和与计算结束减开始。摘要 p_quoted_ns 是 P 查表整轮价合计，d_first_total_ns 只合计 D 附价。
- 使用 pricing 时仅支持 live24 单臂文件，profile 与 target 相对该文件定位。解析后的 config.json 供重放，pricing.json 记录来源和分摊范围。组件估算的适用范围以随包设备说明为准。

## 在途前缀与真实传输

inflight_kv 默认 wait。若另一笔传输正在向同一个 D 提供相同前缀，保留原有等待与共用行为。选 repeat 时只复用已发布的 D 页。两个请求可以分别预留尚未发布的相同页，各自实际占页和传输。后确认的副本在发布时合并相同页，计入 merged_pages，不回扣已支付的字节。不同 D 之间不在此处合并。

- repeat 只支持 split、cache=["local",0]、host_pages=0。wait 的 host_pages 缺省 1，repeat 缺省 0。显式设为 0 时驱逐空闲叶不写回主机。公平对照应给两臂同样的 host_pages。
- summary.json 给出有效 inflight_kv 和 host_pages。repeat 另有 inflight.csv 和摘要 merged_pages。真实传输查 dma_by_kind.pd，逐人查 attempts.csv 的 pd_pages 与 hit_pages。full 或 compact 中查看 events.csv 的 merge 事件，value 是该请求在 D 确认时合并的页数。P 侧 prefill_coalesce 是独立选项。

[在途三人例](../examples/live24/inflight.json) 由两条不同速率的链路供给同一个 D。以 50% 为最低达标比例，运行以下命令选臂并按原配置核账。

```bash
"$S" batch24 --config "$P/examples/live24/inflight.json" --out link --implementation fast
"$S" study24 pick link --percent 50 --out choice.json
"$S" study24 replay link --selection choice.json --out audit
cat audit/full/inflight.csv
```

默认等待时 fast 在 44 ns 才预留，工具后继在 78 ns 释放。independent 允许 9 ns 预留，工具后继在 30 ns 释放。慢链路到达的两页在 47 ns 确认时合并。PD 实传由 20 B 增至 28 B，达标由 1 增至 2，排空由 106 ns 降到 63 ns。若固定旧到达，重复传输仍付 28 B，但排空变回 106 ns。快慢路径不同是这组结果的重要条件。

## 同一程序切回逐轮解码

在途策略和逐轮开关首次随 i16 安装。摘要中的 decode_skip 指请求的开关值，auto 也可能全程逐轮执行。

`decode_skip` 默认 `"auto"`。fast 在关闭逐帧审计、使用固定解码时钟且没有冲突的外部事件时可合并推进。要逐轮执行，在单臂配置或 batch24 候选的 `set` 中写 `"decode_skip":"off"`。保持其余字段和程序相同，输出目录会有 `no_skip.cfg`。普通版和全审计本来就逐轮解码。此开关独立于 `inflight_kv`。两项都用原臂的 config.json 重放。

## D 腾出位置时谁先开算

`d_order` 只对该 D 已经就绪、正在等空槽的人排序。默认 `ready` 沿用接收确认入队顺序。显式 `reserve` 按已取得 D 预留的先后；`arrival` 按本次物理尝试到达系统的时刻，同刻按 dispatch_id。正在解码的人不会被抢占，仍在途的请求不会让空槽闲等。单臂和批量候选都可设置。逐人 attempts.csv 分别查看 arrival_ns、reserve_ns、ready_ns、decode_ns，最后一列才是实际开始解码的时刻。

[五人输入](../examples/live24/order.json) 让四条独立链路同时向一个 D 送页。其中一次解码结束还会触发工具和后继。用同一双时限比较三种排队顺序，再用原时刻冻结后继作对照。

```bash
"$S" batch24 --config "$P/examples/live24/order.json" --out queue --implementation fast
"$S" study24 pick queue --percent 80 --out pick.json
"$S" study24 replay queue --selection pick.json --out detail
cat queue/arms/reserved/attempts.csv
```

## 共享链路计时

wire.clock 默认 "q24"。按 Q24 定点分配速率时向下取整，每一跳完成时刻向上取整到 ns。选择 "fractional" 会在每一跳保留分数余额，跨调度事件继续结算，仍在整数 ns 边界完成。分母限 64 位，扩分后工作量限 127 位。超出范围时该臂报错，批次保留其它臂，不能以不完整结果断言最佳部署。两种时钟都可配原有 wire.policy，结果摘要的 wire_clock 标明选择。

三笔等量传输共享出口，每笔单独需 4 ns。q24 可能用 13 ns，fractional 只需 12 ns。两跳的偏差可跨过一次撤销，并影响工具能否释放后继。见[两跳配置](../examples/live24/link-clock.json)。批量 set.wire 替换整个对象，要在每个重写 wire 的候选中都指定同一时钟。按 commands.csv 和 slices.csv 复核实际服务。

版本上，i17 含 d_order、逐人批量共用 KVT 和旧 Q24。i18 自动保留分数且超域时可能降精度。上述两个版本均不接收显式 wire.clock。使用带此字段的新版本时，请重新运行要比较的整组候选。

## 独立选择 D 接收和 P 归还

d_reservation="poll" 沿用 step 的确认时点。每次新请求进入 D 队、D 步完成或收件等事件唤醒调度时，本轮新增预留上限为批宽减仍在计算的人数。以前各轮的在途者继续占页，不消耗本轮名额。step 会把这些在途者也计入上限。两种策略都在 acknowledged.csv 记录收齐与确认。

p_release 默认为 immediate。选择 step 后，若 D 已经确认 PD 而来源 P 正在计算，源页和 P 负载要等到该步结束才归还。source_ack.csv 仅列被推迟的传输。摘要 source_wait_ns 累加这部分等待。逻辑成功仍按真实末词及工具响应释放后继，撤销的最终回执则要等源页归还。路由器还需等 feedback_ns 才看见解锁。

[异步接收例](../examples/live24/poll.json) 中 D 宽为 1。poll 的第二次预留在 3 ns，与首笔共享链路，first 在 9 ns 才获确认、10 ns 完成，child 同刻释放。P0 正在算 busy，14 ns 才归还源页。此时 child 已经在 P1 完成。将 p_release 改为 immediate，child 在 10 ns 看到的负载从 (2,1) 变成 (1,1)，改选 P0，15 ns 才完成。单改 d_reservation 为 step，第二次预留改至 6 ns，first 在 7 ns 就能完成。

## 配置 ServeFold.live24/1

从 [三人单臂](../examples/live24/parents.json) 修改。必填 schema、p、d、wire、requests。时间用非负整数 ns，worker 和行号从零开始。

- p 为预填充副本数组。每行六个数依次为页容量、批宽、启动 ns、每位置 ns、每轮位置预算、单请求每轮上限。d 为解码副本数组，每行只写前四列。批时长等于启动价加每位置单价乘实际授予位置数。每轮必须推进时钟。
- first_token 缺省 P，P 生成首词，单词请求在 P 结束。选择 [D 端首词](../examples/live24/decode-first.json) 后，每个请求都需 D，第一次 D 计算真实完成时才算首词，输出 d 个词需 d 次 D 授予。
- deployment 缺省 split。P 和 D 独立调度，需要 D 的请求到 P 完成才选择可容纳完整上下文的最少负载 D。D 根据已给定的输出长度上限校验容量。paired 要求等宽，P 与同号 D 共用一条计算时间线，保留独立页区和显式传输。每个 P 须能放下最长提示，split 至少一个 D 可容纳各自需要解码的请求，paired 每个 D 均须能放下。D 需 ceil((p+d−1)/16) 页。
- d_reservation 缺省 pages，D 按页预留，批宽只限并发解码。选 slots 时每个 D 还须按自身批宽限制接收槽，从实际预留到末词或撤销后真正释放一直占槽，包含传输、排队和计算。events.csv 的 wait 值 6 表示缺槽。启用预取时，投机迁移可先于预留。
- [接收槽例](../examples/live24/slots.json) 中 next 在 8 ns 已选好 D，直到 16 ns 才拿到槽，20 ns 归还 P0 的源页。14 ns 的 probe 因此选择 P1，22 ns 完成。改用 pages 后 next 在 12 ns 已经解锁 P0，probe 在 16 ns 完成，join 也在同刻释放。
- d_reservation 还可选 step。D 只在空闲或计算步边界确认 PD 和主机读回。已就绪未开算者保留页，但不占接收计数。计算中与仍在接收的请求合计未达批宽时才可预留。网络收齐后到确认前仍持源页。events.csv 的 wait 值 7 表示等步边界。acknowledged.csv 的 received_ns 和 ack_ns 分列两个时刻，ack_wait_ns 是各笔差值之和，可能重叠。[步边界示例](../examples/live24/step.json) 中 second 在 9 ns 收齐、15 ns 确认，10 和 17 ns 两次派发分别选 P1、P0。同一输入用 pages 两次都选 P0，用 slots 两次都选 P1。
- wire 需要 page_bytes 和 ns_per_page（均正整数），可设 setup_ns（默认 0）、hops（1 至 16）和 policy。shared 共享单出口，fifo 按就绪顺序独占。pages 和 long_first 按页传输，后者优先长提示。可选 paths.groups 用 P 行 D 列指定连续编号的链路组，paths.prices 给每组每跳的 ns/页，主机及迁移仍走公共辅助链路。host_pages 默认每个 D 一页。audit 默认 true，在每个事件时刻重建资源所有权。关掉逐帧检查仍写逐人和资源表。
- cache 默认 ["local",0]。跨 D 迁移时改用 ["demand",页预算] 或 ["prefetch",页预算]，预算为正整数。split 中需要 D 的请求可用 decoder 显式指定零起编号。实际入队仍等 P 完成。[分组双跳示例](../examples/live24/paths.json) 中 move 在 P1 计算时提前从 D0 向 D1 搬一页。dma_by_kind 按实际命令字节统计，migrated_hit_pages 按 origins.csv 的使用次数累计页数。同一迁移可被后续多个请求命中。
- requests 数组按拓扑次序列出模板，id 是唯一非空字符串，p、d 是正整数提示长度与输出长度，总和至多 524288。keys 从首个完整 16-token 页开始，每页一个整数或字符串标签。整条祖先路径确定身份，剩余部分私有。source 可标注来源。
- D 的完整私有提示页仍可驻留和写回。同一模板重试可以复用，其他逻辑请求不能共享。容量紧张时可在 commands.csv 查 kind=1 的主机写回及随后的预留时刻。
- floor_ns 默认零。parents 为更早行的 id 与可选 lag_ns 构成的对象数组。实际释放取绝对下界和各父成功终态加各自边延迟的最大值。失败时等所有父结果到齐，后继记 skipped，不派发，不占用资源。
- tools 按次序列出同一次工具调用的尝试。server 从零连续编号，duration_ns 为正。提交开始计算 timeout_ns，排队也计时，恰好完成算成功。未填超时则一直等。只有超时才按下一项 backoff_ns（默认零）后重投。工具服务按服务器串行，首项立即提交。工具成功返回才释放后继。
- model_timeout_ns 在一次模型实际终止后判定，超过此时长可隔 retry_ns 再派，retries 是额外尝试数。模型重试产生新物理号。工具重试保留原物理号。
- cancel_ns 仅撤销模型，是晚于实际派发的绝对时刻，和模型重试互斥。模型已完成时此项失效，之后的工具按自身 timeout_ns 执行。比如模型在 2 结束，工具运行至 10，cancel_ns=5 仍会在 10 正常释放子节点。已发 PD 传输实际结束才归还资源。新撤销与末词同刻时以末词完成为准。模型终结、工具返回、整条逻辑请求终态分别见 models.csv、tools.csv 和 logical.csv。
- route 缺省 least，按可见 P 负载最少、编号最小选取。feedback_ns 默认零，派发立即加一，只有实际源解锁且报告延迟已满才减一。prefix 优先使用本次提示最长匹配的完整路径上最近一次实际派发的 P。没有路径提示则用 least。历史提示不保证驻留。
- prefill_cache 缺省 false，P 全量计算。设为 true 可在原 P 页容量内复用已预填完成的连续前缀。实际复用以准入时仍在本 P 的整页为限，最多 floor((p−1)/16) 页。16 个位置的提示仍算 16 个，17 个位置命中首个完整页则只算 1 个。D 侧预留、命中及实际传输单列计费。
- route=resident 要求 prefill_cache=true。按派发前已收到的原生发布、驱逐报告，从根连续匹配本次 keys，深度最多 floor((p−1)/16)。优先选可见页数最多的 P，再按可见负载和编号升序。私有页不参与提示，实际重试仍可能复用。feedback_ns 同时延迟释放和驻留报告。同一时刻在 schedule 内发生的驱逐只能影响之后的派发。排队、并发填入、驱逐和报告延迟都会使已报告页数与真正复用量不同。
- override 只能给一个对象，字段 id、attempt、p 分别为逻辑字符串、零起模型尝试号、目标 P。记录原提案后再改派。同目标也记触发，未发生的尝试不会触发，查看 override_applied。slo 含 ttft_ns 和 e2e_ns，均从初次实际到达计，分别到最终尝试首词与逻辑终结。只有成功且两项均不超限才计 passed。

## 复核次序与身份

每个时刻只有一次原生 begin 和 schedule。先退休计算和传输、释放资源，处理真实终结和工具返回，再把外生、父释放和重试按配置行号合并派发，最后调度。同刻选 P 前先纳入到期报告。sample_ns 为可见释放的时刻上界，-1 表示可见窗口尚未开始。策略只读本次输入、既往派发与已报告释放。

logical.csv 的 id 是原始字符串，row 是输入行号。nodes.csv、tools.csv、models.csv 中 id 是 row。identity.csv 用 row（列名 id）与 attempt 关联 dispatch_id。资源表中的 id 是 dispatch_id。逻辑表只列最后一次物理尝试，未派发号和未发生时刻为 -1。按 [attempt.json](../examples/live24/attempt.json) 可见 x 的第 1 次重试对应物理号 2，stop 于 36 ns 撤销、39 ns 才释放，blocked 从未派发。

按 dispatch_id 在 visible.csv 看各 P 的可见负载与路径深度，在 dispatch.csv 看提案与实际决策。requests.csv 查准入、首词、预留、就绪、解码及完成，cancelled.csv 查撤销请求和实际释放。events.csv、reservations.csv、commands.csv、slices.csv 和 resources.csv 可复核解锁、命中、链路争用和占页。frames.csv 记录合并时刻。

compare=true 要求同时给 override，且基线全员有初次实到。三个子目录均独立调用同一个原生程序。base 去掉改派，live 保留依赖并执行改派，frozen 保留改派和模板行号，去掉父门限并固定基线初次实到，模型和工具重试仍在运行中产生。comparison.csv 按逻辑 id 对照。frozen_required_ns 用冻结臂自己的父终态代回原图，frozen_barrier 标注 early、late、blocked、on_time。它只核对释放约束。判断实际影响请对比 live 和 frozen 的逐人结果。

[祖先阻断示例](../examples/live24/blocked.json) 中改派让 root 超时，闭环跳过 child 和 grandchild。冻结分支仍执行这两项，二者都标 blocked。冻结中被阻断的请求即使完成，也不能为更深的后继提供有效释放依据。

## 如何解释缓存工作量

[源页复用与驱逐](../examples/live24/prefill.json) 在 P、D 各两个副本上执行。启用 prefill_cache 时，prefill.csv 按物理尝试写实际所选 P 上的历史提示深度、准入查询、复用页数、P 授予位置数、D 命中与 PD 搬运页数。未准入或未预留的对应观测为 -1。所有成功模型尝试均须满足 computed_tokens + 16 × (reused_pages + batch_pages) = prompt。已撤销尝试保留实际授予。prefill_cache.csv 提供 P 事件和物理占页，source.csv 给每个请求的逻辑租约，共享页不能将租约直接相加。D 命中查 reservations.csv，实际字节查 commands.csv。

[驱逐与报告](../examples/live24/resident.json) 中 P1 在 61 ns 驱逐 A。probe 在 62 ns 到达，此时 P0、P1 可见负载为 2、1。反馈延迟 1 ns 时恰好看见驱逐，选择仍有该页的 P0，只算一个位置，63 ns 完成。改为 2 ns 则两个副本都报有 A，选负载较小的 P1，实际等到 109 ns 准入、重算 17 个位置、126 ns 完成。两次全图均在 165 ns 排空。

resident_events.csv 记录实际发生的可共享页变更，owner_dispatch_id 指向本次驻留的首次发布者，page_index 从零开始。resident.csv 按派发和 P 给出当时已知可复用深度。prefill.csv 的 resident_pages 只在 resident 策略下有值，其他策略填 -1。affinity_pages 只报告 prefix 策略的历史提示。两种信号都不会增减实际计算或传输。

[断开的驻留路径](../examples/live24/gap.json) 中 D 先命中首个祖先页，P0 提早归还该页，随后在 44 ns 逐出它，第二页仍在。P1 只拥有首个祖先页。查询两页提示时 P0 可复用零页，P1 可复用一页。单看末页存在会选错副本。

prefill_coalesce 缺省 false。设为 true 须同时启用 prefill_cache。同一 P 批次内，先调度的成员本轮能完成提示时，可把此前已完整持有和本轮将算完的匹配页供后面的成员使用。参与者在实际发布前各自占页。batch_share.csv 按起始页、连续页数、提供者与消费者物理号列出来源。prior_pages 为其中前几轮已完整持有的页，计入 pages。prefill.csv 的 batch_pages 独立于准入前已有的 reused_pages。派发器看不到本批未来的合算结果。见[两个提供者](../examples/live24/coalesce.json)。

[跨轮同批复用](../examples/live24/carried.json) 把 consumer 改到 P0。8 ns 派发和准入均看见零页，却能在同批复用四页，其中三页来自上一轮。producer 于 12 ns 撤销，该步仍计算到 16 ns，届时由 consumer 发布四页。child 在 16 ns 就可见这四页，比原来早 8 ns 到达。它赶在 rival 前占用 D，rival 在 30 ns 收齐后等到 35 ns 才获确认。三臂达标数都是 3，live 中 child 达标而 rival 失约，frozen 恰好相反。应同时检查 summary.json 的 frozen_slo_disagreement 和 comparison.csv 的逐人结果。

## 逐人结果与重放

observability="requests" 在事件发生时累计每次物理尝试和全程统计。audit 仍独立，默认开启。需要最少开销时可显式设为 false。示例 [people.json](../examples/live24/people.json) 通过 [batch24](batch24.md) 比较三臂。单次 live24、compare 三臂与批量使用同一开关。要查看任一臂的完整事件，把该臂 config.json 中的 observability 改为 full，audit 改为 true，用同一安装版本及实现运行到新目录。

- logical.csv 含全部原始请求，未派发也有终态。attempts.csv 每物理尝试一行，id 是逻辑行号，attempt 是零起尝试号，dispatch_id 连接 dispatch.csv 和 models.csv。逻辑首词取末次尝试，物理首词逐次保留。tools.csv 单列工具。dispatch.csv 只保留提案、实际选择和所选 P 的历史或驻留提示。逐 P 快照、页变化、逐帧与逐轮轨迹需 full。
- P 排队是 admit_ns 减 arrival_ns。p_end_ns 为完成预填的时刻，select_ns 为选 D，reserve_ns 为预留。received_ns 是 PD 或主机读回的末笔到达，没有这种命令时为 -1。ready_ns 为 D 可用，decode_ns 减 ready_ns 为 D 排队。unlock_ns 是实际释放源页的时刻。首词、物理完成、请求取消和实际停止分别见 first_ns、finish_ns、cancel_ns、released_ns。未发生的时刻填 -1。
- p_tokens 和 d_tokens 按已授予的实际工作计费，包括撤销前已发起的整轮。output 是交付量。reused_pages 是准入时复用，batch_pages 是本批共享，hit_pages 是 D 命中。drain.csv 按实际命令计各类字节。启用分段报价时仍有 charges.csv。
- 示例中 seed 尝试 0 于 80 ns 才结束，已超时。尝试 1 仅实算 1 位，于 89 ns 交付首词，工具重试后于 94 ns 成功。stop 于 468 ns 请求取消，475 ns 实际释放，blocked 未派发。least 有 2/5 达标，另外两臂各有 1/5 达标。

输入的顶层 key_pages 可选 1 至 32767，默认 1。每个 keys 标签代表该数量的完整连续页，页大小仍是 16 个位置。比如 key_pages=4 时，一个 64 位置块只需一个标签。相同父路径与相同标签才共享组内各页，实体仍能逐页驱逐。位置数不足一个整组时不提供该组标签。同一批次不可逐候选更改 key_pages。整数与字符串标签不同，布尔和浮点标签无效。

## 大图如何选择观测范围

observability 缺省 full。若只需逐人决策、归属、传输和缓存收据，可显式选择 compact。它保留每次派发和可见状态，省略 resources、grants、batches、frames、service 和 slices 六张明细表。work.csv 按物理号记录实付的 P/D 位置和轮次，含撤销前已发起的工作。drain.csv 给最终物理时刻和帧数。按需查看逐跳服务、逐帧占页和逐轮授予时应选 full。

audit 是独立开关。选择 compact 仍默认逐帧重建所有权。比较两种实现的运行耗时，需统一 observability 和 audit。命令行显式加 `--implementation fast` 或通过 SDK 传入 `implementation="fast"` 可选优化实现。
