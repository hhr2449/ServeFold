# 预制 KV 的可选部署与补测

在安装器所在目录运行，假设已安装在 sf。只读本地文件，不访问设备。

```bash
P="$PWD/sf/libexec/servefold"
X="$P/examples/f24"
pick() { sf/bin/python -IB "$P/python/recommend24.py" "$X/samples.json" "$X/target.json" "$@"; }
pick "$X/window.json"
pick "$X/mixed.json"
pick "$X/mixed.json" --observed "$X/observed.json"
```

第一条输入直接建议 long。第二条输入建议暂缓，先核 ready。第三条带上同一窗口的历史实测，首词最长 585179397 ns、末词最长 655476609 ns，建议 ready，核准花费至最后释放 679506379 ns。更换窗口后旧回执失效。只有 status=recommend 时才有 deploy，reason 说明是模型内全通过还是实测通过。nominal 和 point_rank 是对照列。

## 支持范围

与 [prepared24](prepared24.md) 相同。两个预制包各自按 lag 开始发送，独立收齐，和一个本地请求共用单个串行 D。模型、设备、精度、传输、两路包宽和本地宽度必须匹配。部署建议只针对给出的这个预制工作流。若关心实时 P、缓存和接收先后，使用 [priced24](priced24.md) 的独立 live24 路径，二者的时钟起点不同。

根据样本重建组件表。取标称中位数插值与 15 组原始记录，每组把同一次校准中的两包及本地记录一起插值并重新派发。远端用 368 和 544，本地用 160 与唯一的 224 样本。保留每组各阶段相关性。supported 是该臂有多少种情形三人均过线。全部通过才直接推荐，合格者按标称的长包双倍、其余单倍末词等待之和最小选择。有限情形覆盖率没有概率含义，硬件保证字段为 false。

## 如何恢复

有部分情形通过时，next_run.ticket 包含样本、窗、设备和动作绑定。先核支持数最多的臂，同分按标称优先成本选。下一次读取同一窗口的一个完整候选，不同时测三种策略。若所有情形均失败，返回 no_supported_arm_remaining，留给用户重新标定或放宽约束。

1. 看 critical 的 request、batch、metric 和 margin_ns。batch 从 1 计数。mixed 样例在第三批长包首词超出 39806541 ns。最有影响的单独替换为第一批短包 publish，从 116989526 改为 75309884 ns，经重新派发后最差余量为正 1873101 ns。它定位应测哪一段，不能充当实测通过凭据。
2. 按 observed.json 结构提供 ticket 原值和 events，依次为短包、长包、本地，所有时刻共用从窗口开始的整数 ns。远端依次记录 sent、received、start、verified、published、registered、first、finish、released。本地记录 start、first、finish、released。一次核准包含全部三人，不能只挑最慢的人。票据绑定来源和条件，原始时钟真实性仍由采集方负责。
3. 使用 --observed 文件。若仍需补测，按给出的下一张票据追加入参，保留之前的 --observed，顺序与建议相同。合格即停。spent_ns 按实测臂的最后释放求和。若改变 SLO，需重新筛选，不能把旧判断直接沿用。

旧实测复盘中，原 600/685 ms 五窗直接全用 urgent 时五窗都可行，严格最优四次。选择性规则自动给出三窗建议，另两窗各核一次后五窗合格，严格最优一次。若主要目标是找到全局最优，该早停策略并不适用。

## 第一臂未通过时

```bash
pick "$X/delayed.json" --observed "$X/delay-ready.json"
pick "$X/delayed.json" --observed "$X/delay-ready.json" --observed "$X/delay-urgent.json"
```

第一条返回暂缓，建议再核 urgent。第二条核准 urgent，两次合计 1407887009 ns。每张回执内的 diagnosis 把观测顺序固定，再分开替换服务时间与调度额外延迟。service_only 用实测传输、核验、发布、注册和生成费，schedule_only 仅用实测发令迟到及上一个请求释放且当前请求已就绪后仍在等待的时间。components.delta_ns 是实测减标称。它们是对同一条记录的分解。

短包首词门限 550 ms，标称 544.722 ms，单换服务 538.555 ms，单换调度 597.885 ms，完整观测 591.718 ms。第二批本地请求空等 52.737 ms，推迟第三批的短包。测量前的价格敏感度指向 publish，回执表明还须保留这段派发空档。

## 同一物理工作负载的多个时限

```bash
sf/bin/python -IB "$P/python/bands24.py" "$X/samples.json" "$X/target.json" "$X/window.json" "$X/limits.json"
sf/bin/python -IB "$P/python/bands24.py" "$X/samples.json" "$X/target.json" "$X/window.json" "$X/limits.json" --observed "$X/bands-observed.json"
```

limits.json 每行一对首词和末词时限，覆盖窗口文件中的两个时限。仅限 SLO 不改变派发的预制模型。每组时钟的三种派发结果只生成一次，分档计算达标和分段归因。next_run 挑覆盖最多未决档的臂，平手依次选 urgent、ready、long。已有通过实测优先于未测建议，未通过的臂从该档排除。结果含每档的 deploy 和 reason，下一次建议的 targets 按时限数组从 0 编号。每个物理候选最多核一次。只需一臂预算时，第一张回执后停止即可，其余档仍可拒绝。

多档的票据绑定设备、校准、物理窗和动作，不绑定 SLO。两种程序的票据不可混用。示例接入 window0-urgent 后，450/535 ms 档暂缓，其他四档均选 urgent，总账只付 678957978 ns。

每窗只允许核准一次时，可在两条 bands24 命令都加 --one。按标称价覆盖的门限档数最多提名，平手按 urgent、ready、long。无实测时不放行，有回执后只认该臂通过的门限。这条简单规则在旧五窗和示例五档与多情形方法只核首臂时得到完全相同的 25 个决定。5 次核准合计 3379403083 ns。16 个有解条件全获可行部署，严格最优 10 个。固定核 urgent 同样 5 次，获可行部署 15 个，严格最优 11 个。
