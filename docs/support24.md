# live24 使用范围

ServeFold 0.7.0 的动态调度模型沿用 V24-dev.21，基线为 V23-dev.21。下文的历史版本号用于标识行为变化和旧实验来源。新运行的版本和实际程序见结果目录的 `receipt24.json`。安装方法见[离线安装](install31.md)。

默认 `--implementation plain`，SDK 对应 `sf.live24(config, out, implementation="plain")`。`fast` 使用相同的动态模型，优化输出、最长已派发前缀查找、页引用计数、驻留消息和查询。两种实现按相邻请求的实际前缀复用页编号。三路时钟交点满足相应条件时，fast 可以跨轮推进。超出适用范围保持逐轮执行。这里的 fast 与 `audit` 下按给定输出脚本重放的 Fast 有不同输入契约。

audit 默认为 true。关闭时省去每帧所有权重建。比较两种实现时，audit 和输出级别需要一致。S 指向安装的 bin/servefold，P 指向 libexec/servefold。

```sh
S="$PWD/sf/bin/servefold"
P="$PWD/sf/libexec/servefold"
"$S" live24 --config "$P/examples/live24/feedback.json" --out decision
"$S" inspect24 decision --arm frozen --id join
"$S" live24 --config "$P/examples/live24/decode-first.json" --implementation fast --out decode
"$S" inspect24 decode --id seed
```

## 在途传输和诊断

i16 起可显式指定 inflight_kv="repeat"。默认 wait 对仍在传输的公共页等待，repeat 只复用已发布的页，尚在传输的副本独立占页并传输。仅对 split、local、零主机页启用 repeat。做单因素比较时两边都写 host_pages=0。容量压力、撤回或反序到达会改变共同前缀的归属。对照 [外部样例](pdcompare24.md) 与 [独立核验](audit-study24.md)。decode_skip 默认为 auto。对同一 fast 程序显式写 off 可保留逐轮推进。

安装后能直接使用 [设备计时导入](capture24.md)、[用同一组设备价格比较在途和队列策略](order24.md)、[容量复算](capacity24.md)、[离线精简候选](cover24.md)。也可用 [离线查看器](cover24.html) 打开 portfolio.json 查看精简清单。这些步骤需显式运行。依赖外部轨迹的实验、外部引擎源码、额外 Python 包及设备未随包提供。完整研究脚本见源码包 experiments 目录，安装器只保留支持已记录入口和示例的子集。

## D 已就绪队列与共享输入

i17 起，D 出现空位时可选择 d_order 为 ready（缺省，就绪入队）、reserve（同一端实际预留顺序）或 arrival（物理尝试到达时间，同刻派发号）。三者都只选已经就绪的请求。与在途重传和槽位策略分开。对照见 examples/study24/queue.json。repeat + poll 且空闲 D 的收件与新 P 完成同刻时，后来的 P 只看此前已发布的前缀。i19 起 wire.clock 默认为 q24，与 i17 一致。显式 fractional 采用逐流逐跳约分，分母超过 64 位或扩分工作量超过 127 位时明确报告失败。i18 是自动分数的过渡版，保留历史分母可能导致降级，49 流例确有 1 ns 差异，请勿把它当成这里的显式分数版。见 [两种因素共同改变选型](cross24.md) 和 examples/live24/four-q24.json、four-fractional.json。

逐人档的批次共用一份 requests.kvt，但每个候选仍单独执行。恢复请用原批次根目录的 config.json、各臂 config.json、结果表和回执。只拷贝某臂时可查看该臂的结果，不能单独复用该臂的原生临时配置启动。通过 study24 replay 的 --selection 或 --arm 重算将在独立输出内根据配置恢复输入。

## 逐人模式与按需重放

优先阅读 [从提名到全审计](study24.md)。新档 observability="requests" 记录逻辑终态、实际派发、工具调用与物理尝试，省去逐事件与逐帧文件。audit 仍独立。inspect24 在该模式用 physical 返回物理时刻。查看每轮授予、网络分段与所有权需用 study24 replay。fast 启用 SF_CLOCK24=1 与 SF_QUIET24=1。仅 compact 或 requests、audit=false、本地缓存、无集合通信及无显式报价时可能跨轮。开启全表审计仍走逐轮。每次重放只用原批次同一版本及实现，按已运行配置重算。i15 首次在 fast 的 requests 档启用满槽等待省略，补回计数。不跳过收件、源确认或实际容量不足。安装后可跟随 [独立审计](audit-requests24.md) 从完整输入选型，核对物理尝试与一个失败的冻结诊断。早期 i12 的超时重试初差须在本版重建。

[带条件的组件建议](recommend24.md) 与 [外部逐人记录](pdcompare24.md) 使用各自记录。前者不把推算当作在线实测，后者提供三组不同赢家的离线示例。

## 一次运行多项候选

```sh
"$S" batch24 --config "$P/examples/live24/batch.json" --out study --implementation fast
"$S" inspect24 study --verify
"$S" inspect24 study --arm frozen --id join
"$S" inspect24 study/arms/move --id join
```

[批量计划](batch24.md) 同一请求图多次独立调度。成功臂可单独带走，冻结的原始父依赖和逐人时限差看批次根目录。CLI 遇 partial 输出 JSON 后非零退出，SDK 返回 partial，失败项见 arms/<name>/failure.json。若参照失败，compared=false 时没有完成对比。候选名受 Linux 文件名长度限制，请用不超过 255 个 ASCII 字符的简名。

SDK 的 live24 和 batch24 可接 JSON 字典，保留调用者内容。文件形式的 pricing 按输入文件所在目录查找依赖，只支持单臂。见 [价格与费用表](priced24.md)，d_first_extra_ns 手填附价限 D 首词和宽度 1 的 D。按实际位置及首轮授予记费。可配 p_prices_ns，对 P 每笔实际计算位置按表精确查价。报价缺项会停止该臂并指明缺失宽度。参考 examples/f24/reuse.json 的 11 页复用。设备组件条件估计仍与联合实测分开。inspect24 的 individual_charges 只列有单一物理归属的费用，批次公摊另见 charges.csv。

## 已核对的具体条件

|输入与分支|可核对的行为|证据边界|
|---|---|---|
|feedback.json，默认 P 首词|工具重试、双父汇合与共享传输。三臂通过人数为 2、3、2|i03、i04 安装实跑。i04 两种实现 77 份结果表相同|
|affinity.json，paired|同一后缀不同祖先，换 P 和 D。5 人中 2 人达标|i04 两种实现 24 表相同。策略使用已派发提示的完整前缀，真实复用查 D 预留|
|attempt.json|重试 x 映射新的物理号，stop 在 36 ns 请求撤销、39 ns 源释放|i04 fast。已开始的传输继续到退休|
|decode-first.json，first_token=D|D 第一轮退休才交付首词，单输出也经 D|C08 与 D03 定向用例。用 requests.csv 核时刻|
|blocked.json 与 paths.json|冻结的祖先失败向后传播；固定 D、分组双跳与预取|C07/D02 开发用例。每一配置独立统计|

对应安装包的当前复核范围以同级 START.md 为准。跨版本复用旧例请在新目录重建。配置字段和完成同刻规则见 [live24](live24.md)。[inspect24](inspect24.md) 读取原始 ID、工具、解锁、传输分段及冻结臂原图门限。传输先按命令 serial，再按 part 与 hop 追踪。首次服务前排队为零也可以存在共享竞争。

## P 的驻留、D 的命中与传输

```sh
"$S" live24 --config "$P/examples/live24/prefill.json" --out reuse
"$S" inspect24 reuse --id twin --arm base
"$S" inspect24 reuse --id return --arm base
```

prefill_cache 默认为 false，可设为 true。按每个 P 的实际准入时刻查询完整页，保留至少最后一个需要计算的位置。预填完成后可读，同批尚在计算的页不能被后到者使用。传输期间已发布的页仍可引用。资源表的 P used 是物理钉页数。source.csv 按请求记录逻辑占用，同时在用的两次租约可能共享同一页。prefill.csv 的 affinity_pages 是路由历史，reused_pages 是实际 P 命中，computed_tokens 是 P 实算，d_hit_pages 和 pd_pages 是另一端命中和实际搬运。迁移与主机恢复分列。D04/C09 开发用例已核同 P 换 D、同 D 换 P、LRU 驱逐、在途共享及一页边界。安装版复核以 START.md 为准。动态借页与 P 驻留组合未接入。

## 区分驻留报告与实际命中

```sh
"$S" live24 --config "$P/examples/live24/resident.json" --out report
"$S" inspect24 report --id probe
"$S" inspect24 report --id twin
```

`route="resident"` 要求 `prefill_cache=true`。读档时 resident 给每台 P 的可见深度，prefill 给实际选中那台 P 在准入时的真实命中。owned_notifications 是按首次发布者归属的发布与驱逐事件。该事件在物理系统发生后，路由器按 feedback_ns 延迟接收。先看 resident 的实收快照，不能把同刻调度后的新驱逐提前算到派发。单纯历史亲和可继续使用 prefix。用 least 关闭基于路径的偏好。关闭驻留需同时改路由为 least 或 prefix 并将 prefill_cache 改为 false。

## 同批计算、接收槽与精简观测

```sh
"$S" live24 --config "$P/examples/live24/coalesce.json" --out batch --implementation fast
"$S" inspect24 batch --id c
"$S" live24 --config "$P/examples/live24/slots.json" --out slots
"$S" inspect24 slots --id next
```

- prefill_coalesce 默认关闭，打开须同时启用 prefill_cache。batch_in 和 batch_out 记录提供者与消费者，peer 是另一方的原始请求 ID 和尝试号。例中 c 同批从 a 和 b 各取一页，跨批驻留命中为零。提供者在本轮完成预填时，也可贡献先前轮次已经计算的完整私页，计入 prior_pages。合算只消除重复计算，整提示预留仍独立，未复现设备分轮增量占页。
- d_reservation 默认 pages。slots 还按 D 批宽限制已经预留且尚未释放的请求。wait 事件的 d_slots 指等待接收槽。这会推迟 P 解锁，从而改变后续派发。观察 next 的 source 和 probe 的 dispatch。
- 另可选 step。以 step.json 运行并查询 second，acknowledged 将链路收齐和解码步确认分列，中间等待仍占源页。逐笔等待可能重叠，不能把和当作额外排空时间。D07 的 slots 与此选项语义不同。
- poll 按每次实际唤醒重新计算接收名额，先前已发在途者还占页。D13 下空闲 D 同刻收件和新入队可各唤醒一次，忙 D 按步末统一处理。p_release=step 可将 P 实际解锁推迟到本机步末。用 poll.json 看 first 的 acknowledged、source_ack 和 child 的真实派发。D 的末词可早于 P 解锁。
- observability 默认 full。显式 compact 省略 resources、grants、batches、frames、service、slices，新增 work 与 drain。inspect24 此时返回 work，省去三项未记录明细。audit 独立控制，仍默认开启。不要跨观测范围统计同题加速。

## 尚未核对或未接入

- first_token 缺省 P，此时单输出可以在 P 结束。选择 D 后所有输出都由 D 生成。未对迁移、撤销、链路分组、双跳、D 首词、配对模式的所有组合穷举。路径亲和只反映已派发提示，P 计算分轮见 grants.csv，精简观测见 work.csv。D 的命中与物理传输看 reservations.csv 和 commands.csv。
- [测量适用域](device24.md) 严格区分预制 KV 与完整在线请求。[bridge24](bridge24.md) 是组件费用分解的合成敏感性研究。[prepared24](prepared24.md) 仅用于预制调度。[probe24](probe24.md) 选择下一项测量，命令只读历史输入和模型。没有整条在线联合工作流的新增实测。
- [对手核对](pdcompare24.md) 使用已有 AISim 记录。对照时须明确首词产生位置和命中位置。[clockgap24](clockgap24.md) 重评固定候选的原始记录。随包还可用 pdchoice24.py 加 --step 在提供的三份记录上重评，并运行本机网格。安装包不含外部引擎。
- [公开转换与选择](workload24.md) 自备合法输入，另需 PyArrow。[容量应用](capacity24.md) 含可在标准库运行的离线双窗示例。不要把 1P、2P 与 1D、2D 组成的小网格最优外推到相同卡数的任意切分。
- [费用区间](range24.md) 仅含样本覆盖宽度的分段诊断。检查在线目标会按 first_token 的真实配置返回差项，仍拒绝将历史费用直接套用于联合引擎。

## 两种冻结问题

POLARIS 0286 前四组，P 首词。六种非空拆分 P+D≤4，共 12 个候选。逐人同时满足首词 250 ms 和末词 7 s，64 人需过 61 人。下表为 i02 旧回执的研究结果，未包含原始公开轨迹。

|旧表取法|冻结推荐|实到闭环推荐|对资源选择的影响|
|---|---|---|---|
|每个部署各取自己的 least 到达|1P3D least|1P3D least|加入 1P3D 后选择一致|
|共用 2P2D least 的一份到达|1P2D least|1P3D least|估计 62 人，实际 60 人，少配一台 D|

单表时 1P2D 的 32 个子项都晚发，两条通道各 16 人，分别晚 31.970 和 134.470 ms。两个临界请求的末词由 6999.105 变为 7002.465 ms。i05 改 D 首词后同窗单表的 1P2D 两臂均 60 人，选择恢复一致。复算时保持网格，分别省略和加入 `--freeze-from 2 2`，详见 [操作说明](workload24.md)。
