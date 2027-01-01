# 共享链路会改变 P/D 放置

从安装目录运行。S 指向包内 servefold，P 指向安装后的资源树。每次给一个新的输出目录。

~~~sh
S="$PWD/sf/bin/servefold"
P="$PWD/sf/libexec/servefold"
"$S" j2 --config "$P/examples/j2_23/shared-fit.json" --out fit
"$S" j2 --config "$P/examples/j2_23/background0.json" --out left
"$S" j2 --config "$P/examples/j2_23/background1.json" --out right
~~~

SDK 为 `servefold.j2(config,out)`。三份输入均调用原生 PdEngine，每一臂从空状态开始。时间是合成整数 ns。先看 summary.json 的 choices，接着看 review，再按 cells 中的 folder 找命令、资源和付款记录。

## 第一例 · 为何集中反而更好

两个请求同时抵达，1 ns 完成第一批预填充并给出首词。它们各有一页 4 B 的 KV，孤立传输均需 4 ns。P 有两页。每个 D 也只有两页，每人要预留两页，包含末位置增长。两台 D 各算一步需 1 或 3 ns。第三个请求 2 ns 到，只有首词，必须等 P 解锁。

| 模型及放置 | 三人末词绝对时刻 | 请求 2 等到何时才准入 | 联合达标 |
|---|---|---:|---:|
| 独立配对、分散 | 6,8,6 | 5 | 3/3 |
| 共用链路、分散 | 10,12,10 | 9 | 1/3 |
| 两种模型、集中 D0 | 6,11,6 | 5 | 3/3 |

首词时限 6 ns、末词时限 11 ns 都从各自到达起算。独立估价的两种放置都过线，末词延迟总和为 18、21，提名 spread。实际模拟的共同通路从 1 到 9 ns 被两个配对平分，2 ns 的到达把这段服务切成两行。每笔先付 0.5 B 再付 3.5 B。两份 KV 直至 9 ns 才能发布，源端也要到此时才有空页。集中放置时第二份要等 D0 释放页，无法同时占用链路，先发的请求反而及早释放源。最终只有 compact 全员达标。

在 fit/impact.csv 找 index=0、id=2，看 admit_ns 和 ttft_ns。沿 fit/p0-coupled/ 下的 events.csv 和 resources.csv 找到源端 unlock 和 D 的 publish。按 commands.csv 的 serial 联结 slices.csv。reservations.csv 记录预留、命中和需传的页数，requests.csv 记录首词、可见、解码和末词。first_shared 给首次共同服务的物理片段，cross_pair_ns 才是所有不同配对并发服务时长按链路累计的值。每个 pN-*.json 都可直接作为普通 j2 配置单臂重放。

## 背景流反例 · 给每对单独校价仍会错

背景例各有两个同时到达、同形的请求，P、页价和候选次序完全相同。0 号任选 D0 或 D1。D0 与 D2 共一条链路，D1 与 D3 另共一条。1 号在 left 中固定去 D2，在 right 中固定去 D3。时限 1/8 ns。

| 背景去向 | 选 D0 的末词 | 选 D1 的末词 | 共同通路选择 | 孤立价选择 |
|---|---|---|---|---|
| D2 | 10,10 | 8,6 | use1 | use0 |
| D3 | 6,6 | 12,10 | use0 | use0 |

限定为对每个 P/D 配对给一个与其他配对无关的固定时延。两人用同一批启动，D 各不相同，后面也没有请求。在这种模型中，0 号选择 D0 和 D1 的完成时刻各自不随背景去向变化。背景这一人的失败数和耗时是两候选相同的加数。若相减后仍并列，0 号完成时刻相同，排空和实付字节也并列。固定平手次序无法得到上表的两个相反赢家。若背景本身超时，独立方法只能拒绝。可把两份输入的顶层 pair_ns_per_page 同设为 [[6,4,4,4]]，两臂预测并列。同设为 [[8,4,4,4]]，两窗都预测 use1，错误移到第二窗。

## 合同

* ServeFold.j2compare/1 包含 system、groups、placements、slo 和可选 pair_ns_per_page。system 沿用 [J2 原生参数](j2_23.md) 的 p、d、requests、wire 和可选 host_pages、cache。请求的 src、dst 由 placements 的 routes 按行提供，每行 [P,D]，只生成一词时 D 为 -1。比较要求无撤销、启用链路，暂不混入计算通信包。单臂原入口仍可跑撤销和计算通信。
* groups 是 P 行 D 列的矩阵，组号从 0 连续。相同组共享整条物理路径，每条路径有 wire.hops 跳，每跳按 wire.ns_per_page 与 setup_ns 收费。独立估价保留同一配对内的争用，不同配对各用自己的链路，默认沿用物理页价，可给同形正整数价表 pair_ns_per_page。两边的主机存取和跨 D 迁移使用同一规格的额外总线。原始单臂 wire.paths 的 groups 和 prices 分别为组号矩阵和逐组页价。
* 先排除容量阻塞者。其余按联合失败人数、末词相对延迟之和、末次资源排空、实际传输字节依次升序。精确同分列出 ties，按输入次序取 pick。合格比例未达 required_percent 时 deploy 为 null。所有臂都阻塞则没有排名。review.unsafe 表示独立模型选中的方案在共同通路上过不了门槛。该判断只适用于输入所给资源和时钟。


## 用自己的请求和部署

~~~sh
"$S" j2 --config "$P/examples/j2_23/fan-in.json" --out fan
~~~

fan-in.csv 有两条同时发往 D 的请求和一位等源页的观察者。两个 P 到同一 D 的流量共用链路，发往不同 D 时互不影响。独立估价选 stripe，末词为 6、6、6 ns。共同通路实际为 10、10、10 ns，0/3 达标。paired 和 head 均 3/3 且同分，按输入次序取 paired。观察者原始到达 102 ns，经归零变成 2 ns，等到 9 ns 才进入 P。

复制 fan-in.json 与 CSV 放到同一个可写目录后再改。input.trace 相对于配置文件解析，也可用绝对路径。input 的 format、start、limit、speed 调用同包 ingest，原件与规范化表的身份和时钟保存在 input/manifest.json、trace.csv、ids.csv。传入 input 时去掉 system.requests。CSV 至少需要 arrival_ns 或毫秒 timestamp、input_length、output_length，可加 request_id 和空格分隔的 16 位置完整页整数标签 prefix。只支持外生到达。stop_after 在导入时截短生成长度。每一格从空状态开始，显式导出逐事件表，适合小窗逐人核对。

除逐行 routes，还可给每个候选一个 policy。窗口内按归零后的行号 i 从 0 起，源为 i % P。paired 目的为 i % D，stripe 目的为 floor(i/P) % D，head 按首标签对 D 取余，无标签时用 i。三者都给只出一词的人填目的 -1。显式表和规则可用于不同候选。

summary.json 的 impact 按候选列出从独立改到共享后达标变失败的 lost 和恢复的 recovered，均为窗内 id。differences 按字段给人数和首次变化。事件按两侧较早的绝对时刻、同刻按 id，达标变化按到达、id。impact.csv 以候选从零开始的 index 和窗内 id 为键，含两侧时刻和逐人达标。用外部文件时多给 external_id、从 0 起的 source_row、未经归零和加速的 source_arrival_ns。被容量否决的候选可查 cells 下的 reason，没有时间表。

### Qwen-B 复核

已有完整 Qwen Bailian B 原件时复制 examples/j2_23/qwen32.json 到原件所在目录，将原件命名为 qwen_traceB_blksz_16.jsonl 或改 input.trace。用相同命令指定该配置和新目录。导入器校验整份原件摘要。包里不附原件。

示例选第 153600 至 153631 行，三倍到达，P 各 181 页。两源各有独立出口。首词 250 ms、末词 5 s、要求 95% 的同一批人同时达标。stripe 从 23/32 降到 21/32，窗内 24、28 即原始 153624、153628 失去达标。查 p1-coupled/ 的 16、18 号并发传输和 22 号的入场，再查后两位的首词。此窗没有可部署项。这是公开请求在给定合成时钟下的模拟，未测量在线预填充。


## 一条新增通路给哪台 P

~~~sh
"$S" j2 --config "$P/examples/j2_23/uplink0.json" --out morning
"$S" j2 --config "$P/examples/j2_23/uplink1.json" --out afternoon
~~~

两台 P 各有一个出口，只能给一台增配第二条。split0 拆开 P0 到 D0 和 D1 的通路，split1 给 P1 拆开。两项均为三个组。每个窗各配对都传一次，价和字节完全相同。morning 中 P0 的两笔同时到，P1 的两笔错开。afternoon 交换两台 P 的到达。

独立估价对同一窗两项给出相同的逐人事件，按次序取 split0。共同通路只有 morning 的 split0、afternoon 的 split1 达到 4/4，另一项 2/4。review.order_affects_slo 在两窗均为真，qualifying_ties 给出独立提名同分项中实际过线的名字，unsafe 仅针对按次序取出的那一项。两项都过线且时间不同，或都失败时，order_affects_slo 为假。

placements 中可以给各项独立的 groups 取代顶层默认值，每项都给时可省略顶层 groups。每个 cells 项的 path_count 为组数，比较时自行给等成本方案，评分不含购买价格。完全相同的路由表、分组和页价在同次选型中只执行一次，以 cells 中的 folder 定位原表。impact.csv 仍保留各自 index。

若用 qwen32.json 复核，把 placements 改成下列两个候选，其他原样。

~~~json
[
  {"name":"split0","policy":"stripe","groups":[[0,1],[2,2]]},
  {"name":"split1","policy":"stripe","groups":[[0,0],[1,2]]}
]
~~~

从原有两组增加到三组，给 P0 加通路消除 90.8 ms 共同服务，给 P1 加消除 210.88 ms。给 P1 加时末词延迟总和、排空和共同服务时间全都更低，达标人数却是 21 对 23。给 P0 加使 16 号早 32 ms 发布，22 号能早 32 ms 入场，24 和 28 号首词各早 22.32 ms 并恢复达标。该窗两种扩容都给 deploy=null，首选排序只用于进一步分析。


## 区分改价、排队和共同分带宽

~~~sh
"$S" j2 --config "$P/examples/j2_23/price-only.json" --out price
"$S" j2 --config "$P/examples/j2_23/masked.json" --out fifo
~~~

当 pair_ns_per_page 中有值与物理页价不同，额外执行 uniform。它保持配对链路独立，统一改成 wire.ns_per_page。读 choices 时依次看 independent、uniform、coupled 的 deploy，读 attribution 时用 independent_to_uniform 看校价，uniform_to_coupled 看共享。impact 保持起点和终点的总差，impact.csv 追加 uniform 各列。若原来已同价，第一步跳过。同一输入下，review.price_changed_deploy 和 groups_changed_deploy 记录分步改选，changed 给总改选。两个候选都不能部署时即使首选变化也不算改选。这个分解固定先改价后改拓扑。

| 例 | 独立估价 | 仅校价 | 再合并通路 | 原因 |
|---|---|---|---|---|
| price-only | use1 | use0 | use0 | 只有一人，两独立链路，改价已足够引起反转 |
| masked | compact | spread | compact | 1 号先因校价恢复达标，继而因排队失败 |

masked 中 spread 两份包同在 1 ns 交给网络。校价后独立时均可立即发送。FIFO 共同通路上，第一份在 [1,5) 服务，第二份在 [5,9) 服务，1 号从 8 延至 12 ns 末词，超过 11 ns 时限。两笔没有同时付费，cross_pair_ns 为零，cross_pair_wait_ns 为 4。first_cross_wait 标出谁等谁。结论只看总决策会漏掉两次变化。

每个完成的原生 J2 臂都有 service.csv。按 serial、part、hop、link 与 slices.csv 对齐。commands.start_ns 在此记入网，lane 是末跳。service 的 entered_ns 是进入这一跳，eligible_ns 已加本跳 setup，first_service_ns 为实际开始传输，queue_ns 为后两者之差。跨跳和逐页分别记。pd_queue_ns 累加所有 P→D 包的等待，cross_pair_wait_ns 只计等待期间由其他 P/D 配对占用的部分。两人同时等 4 ns 会记 8 ns，不能与按物理链路累计的 cross_pair_ns 相加。


## 两个同价方案，哪笔传输拖累了谁

~~~sh
"$S" j2 --config "$P/examples/j2_23/capacity.json" --out cap
~~~

两个 P 到两个 D，只能买三条通路。P0 容一页，P1 容两页。首词限时 6 ns，末词限时 11 ns，要求全部六人通过。配置中的 explain 指定按 split0、split1 的顺序诊断，前者给 P0 拆分通路，后者给 P1。先看 cap/explain/result.json。summary.json 的 explanation 返回同一份结果。

| 估计量 | 拆 P0 | 拆 P1 | 判断 |
|---|---:|---:|---|
| 最忙出口累计服务需求 ns | 8 | 12 | 拆 P0 |
| 按到达估算的峰值积压 ns | 7 | 8 | 拆 P0 |
| 同时满足两个时限的人数 | 5/6 | 6/6 | 拆 P1 |

两个简单对手只读输入。对需要 D 的请求按完整提示页数乘以物理页时再加一次 setup，作为首跳的工作量。busiest_ns 取各组累计工作量的最大值。backlog_ns 在每组从空队列开始，按到达时刻扣掉此前可完成的工作，再加入本笔，取所有时刻的最大剩余工作。二者都取小，同分按原始 placements 的次序。rules 下的 passed、qualifies、fewer_passed 是对提名做的物理复核。它们从未参加简单规则的决策。

实际 P0 只有一页，三笔本来就在错开发，拆出口无助于吞吐。观察者自己没有传输。按下列顺序读 cap/explain/ 四表。

1. requests.csv 用 id 或 external_id 找 observer，原始行 2、相对到达 2。两臂首词为 9 和 6 ns，TTFT 为 7 和 4 ns。优先查看 before_ok 和 after_ok。prior_batch_ids 给同一 P 上一批的请求。idle_before_admit_ns 从上一批结束和本人到达中的较晚者算到入场，只表示入场前最后一段空闲。
2. admissions.csv 的两行 id=2 都指向 0 号释放。观察者需一页，解锁前零页。只列出入场前已到、前一帧不够、仅有一个解锁者，按那一笔 PD 实付页和同刻全部入场页能对上容量账的情况。空表不能证明从未等过页。
3. transfers.csv 中 split0 的 0 号在 1 ns 发送，8 ns 才发布并解锁，split1 在 5 ns 已发布并解锁。两笔都只有 4 B。命令号 serial 仅在同一臂内关联，跨臂以请求 id 关联。
4. contention.csv 的 split0 在 [2,8) 有 0、1 号相互分带宽，split1 没有。按方向逐条列出跨配对的 sharing 或 waiting，同一物理片段可有多行，不能直接求和。transfers 中 shared_ns 含同配对，peer_ids 只列跨配对。完整付款和原生逐跳服务仍查 cells 指定的目录。

### 已有结果可以离线解释

有完整 j2compare 目录 cap 时，新建与它同级的 why.json，内容如下。可以反向对比，不再执行原生臂。

~~~json
{"schema":"ServeFold.j2explain/1","comparison":"cap","candidates":["split1","split0"]}
~~~

~~~sh
"$S" j2 --config why.json --out why
~~~

comparison 相对于配置文件。要求选择两个成功完成的物理候选，两者请求、源与目的路由、设备参数、页价、组数与实现相同。唯一允许变化的是物理分组矩阵。独立对手的估价不进入这两条物理时间线。需要保留子目录的原始配置、命令、切片、批、资源和身份文件。保留各臂的 service.csv。此模式会核对配置摘要、身份清单、归因所用原表、逐人合同和已存分数。explain/result.json 的 choices 仅在两项中排序，deploy=null 时不推荐部署。第一项到第二项的达标变化见 lost 和 recovered，first_slo_change 给第一位及直接有关的解锁与传输。调换比较顺序，得失相反。


### 同分、比较方向和归档身份

~~~sh
"$S" j2 --config "$P/examples/j2_23/tied-users.json" --out tied
~~~

A 和 B 都有 1/3 通过，恰能满足例中 33% 目标。同分时按原始 placements 次序取 A。A 只有 last 达标，B 只有 first 达标。配置把观察方向设为从 B 到 A，lost 为 [0]，recovered 为 [2]。离线反向查看，两组得失对调，物理和简单规则的同分次序始终以原始 placements 为准。两个候选的局部排序只比较这两项。

保留整个运行目录。以原比较的 summary.json 和 config.json 为依据，evidence 保存本次 input 清单摘要、候选到物理子目录的对应和各个已完成物理臂的输入、输出与执行回执摘要。用外部输入时还核对规范化的 trace.csv 和 ids.csv。旧目录没有 evidence，或混入其他运行的数据，离线归因会拒绝。不要在旧目录补抄摘要。已存评分仍可直接读。该检查面向归档错配。

[同一网络全表仍会反选的例子](observer23.md) 进一步区分网络记录与等待源页的本地请求。
