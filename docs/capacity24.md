# 用有限次回放规划容量

在 Linux 安装树下只需 Python 标准库。capacity24.py 处理已知请求图的离线部署选择。直接给定历史时可以不跑目标图，只作预测。后续验证时，路由仍按 live24 的可见状态执行。

## 用两张图做一次推荐

先令 SF 指向安装根目录，在自己的空目录运行。下例第一次为复用建完整档案，第二次只从第一张图选固定动作，第三次给新图三次预算，从最小资源起现场核验。日常只需规划一张图时，可直接用第三条命令，把 --method first 换为 --method exact 就能在预算足够时比较同档所有方案。

```bash
P="$SF/libexec/servefold"
app="$P/python/capacity24.py"
demo="$P/examples/workload24"
cli="$SF/bin/servefold"
python3 -IB "$app" "$demo/small.json" archive.json --replicate --method catalog --cli "$cli"
python3 -IB "$app" "$demo/next.json" prior.json --replicate --history archive.json
python3 -IB "$app" "$demo/next.json" check.json --replicate --method first --budget 3 --cli "$cli"
```

历史一窗推荐 1P1D-least，属于 prediction。第二窗 1P1D 未过，再跑 1P2D 过线，报告 minimum_size。要选定同档胜者，还需比较其余三台动作。查询 check.json 的 decision.unchecked 了解候选缺口。decision.selected 包含同人过线数、未通过身份、首词和完成分位、排空、传输及冻结偏差。逐臂查 arms 下的 people 和各 CSV 散列。

## 输入和成本

- 使用 [工作负载转换说明](workload24.md) 的 ServeFold.live24/1 固定价 split 输入。基准 route=least，每人一个请求，无撤销、工具、重试、比较和 override。每个时限取配置 slo 中的正整数纳秒值。通过人数向上取整，默认 --percent 95。每人首词、完成都过线才计一人，未全员终结成功的部署不参与择优。
- 拆分顺序为 1P1D、1P2D、2P1D、2P2D、1P3D、3P1D，按给定池大小取能容纳的候选，选各自前若干台。--replicate 只用于池内同构，显式允许各池最多三台，缺少的拷贝第一台价格与容量。单 P 只用 least。多 P 再加派发历史 prefix 和 least 强制首个逻辑请求去 P1 的 move。总计最多 12 项。依次最小化 P+D、(P+D)×排空绝对时刻、完成 p95、声明顺序。起点按 0 计，时积单位为副本纳秒。
- --budget 是可以评估的候选臂数，一次闭环、一次冻结各算一臂。一个批次内的多个臂分别计费。默认只保留紧凑 JSON。要保留每一轮原生配置和所有输出，指定 --retain 新目录。在有 batch24 命令的版本可加 --batch，将一轮提交为一个计划。只要一臂调用失败，应用就停止，不跳过失败候选。如需排查部分执行时的原生文件，运行前指定 --retain。
- 结果中的 rounds 按真实查询顺序分组。closed、frozen 是该决策所需的闭环与冻结计数。mode=replay 时只读取已有回执，不花新的执行次数。计数不等于运行时间。

## 按目标选择

|参数|做法|完整 12 项时的执行数上限|
|---|---|---:|
|--method exact|按副本总数逐档闭环，首个合格档比完即停|12，完整档累计 1、5、12|
|--method first|同序逐项闭环，首个合格即停。若恢复时已有可行闭环，只查更小的规模|12|
|--method ladder|只加 D，沿 1P1D、1P2D、1P3D 闭环，过线即停|3|
|--method full|每项都闭环|12|
|--method own|每个拓扑先各跑 least，干预只用本拓扑的旧到达|6 闭环加 6 冻结|
|--method common|用同一图 2P2D least 的到达，其他候选都按该时刻冻结|1 闭环加 11 冻结|
|--method catalog|一次保存上述所有不同臂，决定按全闭环|12 闭环加 15 冻结|
|--history 一份或多份文件|历史各窗都合格的闭环候选中按资源、累计时积、最差完成 p95、声明顺序择一|当前零次，另列历史闭环数|

前三种可在预算用尽时提前结束。其余固定比较须有完整预算。own 及 common 把基准本身的实际分数直接计入，没有重复执行同一个基准。每张旧表都由当前图对应的 least 闭环产生。冻结只改绝对最早时刻并移除原父边。按原约束重新检查该臂自己的父终结时间，正偏差为晚发。旧表的排名可能改变，仍需闭环证明。catalog 和 common 要求至少能形成 2P2D。--history 需要历史文件含全部闭环候选，版本、价格、设置与时限可比。程序拒绝完全相同的请求列表重复计入。是否有部分源用户交叠，按 ids.csv 的原件身份核对。

## 读懂状态

- optimal 已验证选择及所有可能赢过它的同档和更小方案。minimum_size 仅证明副本数，feasible 只证明选中项通过。unchecked 是还没闭环验证且可能影响这个判断的候选。
- prediction 来自历史或冻结，所选动作尚未在当前图闭环核验。no_common_choice 表示历史窗没有共同合格部署。
- no_verified_choice 表示预算、已查动作或冻结比较不足以给出可行结论。no_solution 只在闭环查完声明的候选且都不合格时返回。

同图重算用 --replay，要求配置、用户、依赖、价格与时限散列匹配，文件须含当前策略要查的臂。若要用不同图做推荐，使用 --history，只迁移动作。下例复用刚才的档案，只读取初始预算内需要的臂。

```bash
python3 -IB "$app" "$demo/small.json" cheap.json --replicate --method exact --budget 5 --replay archive.json
```

## 已有部分结果时只补缺项

--resume 要求同一张图及同样的池、价格、时限、拓扑设置和执行语义。接入新的调用时，版本及构建身份还需相同。新预算只计补查的执行次数。旧记录中仅纳入闭环臂，重新检查原到达约束并重算同人分数。prior.closed 和 prior.ignored_frozen 分别是继承的闭环数、未采信的冻结数。decision.reused 与 decision.queries 列出实际候选。原始文件保留，写入新回执。

以上方的 check.json 为例，1P1D 不合格、1P2D 合格后，最低台数已知。给 --budget 0 可只用现有证据。要证明这个 1P2D 也胜过全部三台方案，给三次预算，应用只补查缺少的三个 2P1D 动作。

```bash
python3 -IB "$app" "$demo/next.json" current.json --replicate --resume check.json --budget 0
python3 -IB "$app" "$demo/next.json" complete.json --replicate --resume check.json --budget 3 --batch --cli "$cli"
```

可与 exact、first、full 搭配。full 必须够跑全部剩余候选。若只剩一份含 2P2D 闭环及其余冻结的旧档案，零预算只能给出该 2P2D 的可行性，不能把冻结中另一个低成本候选当作已验证。要调低目标开销，可让 first 从更小的规模开始补查。若跨图，仍应只用 --history。

## 核查冻结表的提名

当 --method common 或 own 给出建议后，--method verify 从 --resume 档案中找到同一候选，只在尚未闭环核过时调用一次引擎。它不把其他冻结臂当成备选真值。decision.verification 包含候选、预测与真实通过人数、门槛、增减名单及 accepted。若核验不合格，顶层 decision.choice 仍可能有一个此前已验证可行的部署。没有已知可行者时为 null。--method exact 可接着补查更小者与同档替代方案。以下以旧表档案 old.json 和它的原输入 base.json 为例。

```bash
python3 -IB "$app" base.json old.json --replicate --method common --batch --cli "$cli"
python3 -IB "$app" base.json checked.json --replicate --resume old.json --method verify --budget 1 --batch --cli "$cli"
python3 -IB "$app" base.json repaired.json --replicate --resume checked.json --method exact --budget 5 --batch --cli "$cli"
```

--implementation 默认 plain。可在调用已安装 CLI 时选择 fast，同一批次及后续增量核验用同一实现。支持配置 observability=requests 的版本可以按请求记账，保留每个物理尝试与逻辑身份的对应。需要原生诊断时用原输入和相同动作按 full 重放。不同观测档的回执不可用 --resume 混合。

## 在一次核验失败后试一个明确的保底配置

若 checked.json 中 decision.verification.accepted 为 false，并且只够再跑一项，--method probe 可按名字指定想检查的配置。例中用一台 P 和三台 D，须属于当前网格。下例接着前一节的 checked.json 运行。

```bash
python3 -IB "$app" base.json fallback.json --replicate --resume checked.json \
  --method probe --candidate 1P3D-least --budget 1 --batch --cli "$cli"
```

decision.verification 是本次指定项的实际通过人数和资格。decision.choice 是所有已核闭环中的最优可行项，可能不是指定项。如果指定项已经在旧档闭环执行过，不会再次运行。需要确认还有没有更小的方案，可再接 --resume fallback.json --method exact。也可以省去 --resume，直接验证从另一张图迁移过来的部署名称。未查的更小规模依然列在 unchecked。

## 一次运行完成提名、复核和补救

安装到 SF 后，示例程序只依赖 Python 标准库和该安装。先试五人的内置图，将原先的 1P1D 提议交给当前图验证。若不合格，先试 1P2D，再用剩余预算检查更小或同档的方案。

```bash
P="$SF/libexec/servefold"
X="$P/examples/workload24"
python3 -IB "$X/resolve.py" "$X/next.json" answer --cli "$SF/bin/servefold" \
  --replicate --candidate 1P1D-least --fallback 1P2D-least --budget 5 --goal optimal --audit
cat answer/decision.json
```

此例花两次闭环就能证明三台最少。再查完同档三项，1P2D-least 仍第一。--audit 保留每轮原生结果并单独用 study24 replay 全审计重放最后选中的闭环，检查 decision.json 的 audit 为 matched，费用另计一次。没有合格项时不重放。省略 --audit 仍保存每步 JSON，包含执行过的候选和逐人数据。每次使用新输出目录。

也可从[公开长提示输入](workload24.md)的 forest/config.json 自动生成提名。下面先按共同旧表预测，再核对所提名的配置。若没有任何已核合格项，先查指定的保底配置，仍未达到目标则按资源数补查。

```bash
python3 -IB "$X/resolve.py" forest/config.json forest-answer --cli "$SF/bin/servefold" \
  --replicate --nominate common --fallback 1P3D-least --goal optimal --budget 12
```

未传 --candidate 时默认 common，可选 own。新建提名要另付 shortlist_closed 和 shortlist_frozen，完整网格分别是 1+11 或 6+6。外部给定动作名称只计本图核验。--budget 限制在此之后新增的闭环次数 live_used，已核过的动作不重复计费。示例默认 fast，底层 capacity24.py 默认 plain。--goal feasible 只需找到可行项，minimum（默认）要求已排除所有更小的动作，optimal 还要求比较同档所有动作。satisfied=false 时查看 status 和 unchecked，可用 last_receipt 指向的文件继续 --resume。no_solution 表示全网格已排除，目标已查清，choice 为 null。

若只需要证实台数，使用 --goal minimum。假设已验证 2P1D-prefix 合格，1P1D 尚未执行，接着只查 1P1D 就够。若它失败，三台最少，不再为同档替代项付费。仍要决定同档的路由时改用 --goal optimal。

### 复现一项失约提名和补救

使用[公开会话转换说明](workload24.md)的同一 WEKA 首片和 PyArrow 环境，沿用上节的 P、X 和 SF。四棵树首次到达同时发生。以下命令使用完整的补救预算，包含一次获选臂重放。

```bash
python3 -IB "$P/python/workload24.py" weka "$WEKA" forest-d --rows 94 103 106 109 \
  --base "$X/pressure.json" --speed 20 \
  --expected 74b2679bf6a2786df097fa059c06f9d6b47cf8b4073680427e7a4a0d2d0121d6
python3 -IB "$X/resolve.py" forest-d/config.json forest-d-plan --cli "$SF/bin/servefold" \
  --replicate --nominate common --goal optimal --budget 5 --audit
```

检查 forest-d-plan/decision.json 的 stages。i16 的 91 人至少 87 人达标，旧表对 1P1D-least 的预测是 87，闭环 85，失去 w94.5 和 w109.5。已核的 2P2D-least 可用。再查同为三台的四项，2P1D-prefix 得到 91 人并在同档胜出。费用为提名 12 项、补查 5 项和重放 1 项。若没有旧表且只需一次正确决定，直接对 forest-d/config.json 运行 capacity24.py --replicate --method exact --batch --implementation fast --cli "$SF/bin/servefold" 并给新输出文件，只需要 5 次闭环。

### 如何识别错放的回执

恢复、按顺序揭示和读取历史时，程序会核对所用动作的实际 P、D 编号和版本，并按逐人结果重算原门槛的分数。历史动作还需共享同一组请求身份。新采集的容量执行回执含 receipt_sha256，对除该字段外的 JSON 内容按排序键计算，发现改动即拒绝。追加回执中的 prior.receipt_sha256 指向被复用的上一份记录。旧文件没有这道整份校验，仍做动作及分数复算。该字段用于发现误改，不能替代来源认证。需保留原生文件时用 --retain，或在示例使用 --audit。
