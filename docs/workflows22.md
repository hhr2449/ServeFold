# 离线研究入口与可使用范围

首次使用建议从[离线 12 条 CSV 定位、单点干预和联合评分](transfer22.md)开始。

从[一份配置完成选型、干预、价格和时限复核、报告](review22.md)开始。包括公开 Qwen B、规模归档、设备配置与无需外部输入的示例。

以下例子假设当前目录下有按 README 安装的 sf。命令中的路径均为 Linux 路径，目录应可新建，程序默认不联网。结果请放在安装树之外。可信度与软件行为的适用范围要分别注明。

~~~sh
S=$PWD/sf/bin/servefold
P=$PWD/sf/libexec/servefold
"$S" choose --trace "$P/examples/pick22/arrivals.txt" --grid "$P/examples/pick22/grid.txt" --ttft-ns 15000000 --e2e-ns 130000000 --query all
"$S" research --config "$P/examples/research22/placement.json" --out placement-study
"$S" placement "$P/examples/d22/mixed.json" resources
~~~

## 选择预算内的 KV 配置

choose 采用给定的顺序，first 返回首个可行项并停止，all 扫描到末项。首行写配置数量，其后每格为副本数、每个副本的 batch、budget、pages、chunk 四整数，末尾是 affinity。chunk=0 表示不限。副本和页必须在程序的合法范围。first_feasible 按 0 起算。首个例题应得 0111，所选下标为 1。verdicts 为各格判定，source 说明复用了哪一格。可用 --method full 与 --method stop 核对结果。

这里要求 TTFT 与 E2E 的 p90 分别不超过限值。若要求同一批人同时达标，请使用 simulate 或 search --config 中的 ttft_ms、e2e_ms 和 min_rate。输入的共享身份和页长需要匹配，元数据未核准时不可沿用费用表。使用 --clock @replay-offline:FILE 时需自行提供逐步确切五维费用表，缺少坐标会报错。动态估价另需本机预备的 AISim SDK 与相符的模型数据。同步 replay 采用聚合的单池费用语义，不能直接外推到 PD、多机或异步执行。

## 策略与资源

- experiments/online22 包含仅读取当次可见状态的在线策略。用安装包的 Python 运行 `campaign.py QWEN_B NEW` 需要完整 Qwen B 公开输入。运行 `pair_guard.py 129 145 11000000 8 1024 128 --closed` 只针对两个封闭请求、空双机、无其他负载、固定共享前缀、P16、Q768、位置钟。最后两个数字是服务上限。真实未来生成长度不可作为策略输入。
- `restart examples/f22/preempt.json` 和加 `--remaining` 分别模拟抢占后重新按初始长度和按剩余长度计算。输出中的 extra 为超出原始目标的词数。默认使用单位步长。外部上游绑定需要独立研究环境和代码，随包运行请省略 --native-root。该控制器与 bin/sarathi22 是分别实现的两条路径。
- `lead build` 可从本地配对生成观测生成费用模型。`lead select` 接受第一条和全部请求的两项时限。限同采集协议、模型和测量范围。

- 多模型共享池的合成示例使用 `research --config examples/d22/pool-study.json --out placement-run`。公开源码不附 Azure Code 的请求片段。

- [单配置完成策略与预算选择、主动干预和迁移](transfer22.md) 使用 `research --config examples/research22/qwen.json --trace 路径 --out 结果`。支持用户 CSV 或指定公开完整 Qwen B。开发窗选择先落盘，再按时间顺序导入迁移窗。

- online、study、research 的 online 研究支持静态池内置策略 publication 值 reserved 与 completed。前者按已预留的前缀判断，后者在步完成后才发布该步可见前缀。完成后发布仅支持外部到达的静态池内置调度。Python 策略或逐次 views、生命周期和任务图不走此模式。
- [策略、预算及强制改派](research22.md) 的 paired 模式比较预填充和解码链上的策略。单独调用 intervene --help 查看锁定分叉、完整重放、已提交输出与生成核对。策略库由安装包提供，名称以 dll 结尾的两个插件实际为本机 ELF 共享库。
- placement 研究读取任务、设备、传输路径与绑定。mixed.json 的两模型共享计算队列和通信资源，输出含调度、租借、归还和链路时序。loanfork.json 比较同切点的共享与独立通路。这里的外部绑定给定，不能把回放绑定称作在线优化。rental.json 给出租用约束。使用 receiver.py 时需要指定 receiver.json 和 bin/cluster22，属于定制接收队列研究。
- [精确统计与复查](metrics22.md) 面向按配置执行的集群模拟。replay_grid 是逐人输出的同进程 SDK，单进程一次处理一个网格。其输入为 KVT1，固定计费方式不需要外部估价器。回调参数依次为配置下标、按请求 ID 排列的小端七个 int64 的记录流、累计计数。记录字段为 id、send、admit、first、finish、hit 和 preempt。

## 外部输入与设备决策

- `forecast build` 从原单池先验和用户提供的同条件自适应采集拟合本地时钟，`forecast select` 读取本地任务并通过安装包内的 servefold-H 自由运行，分别给出个人联合与分项 p90 选择。只适用经确认的同机 B12、Q384、P16、TP1、无共享、144 至 288 页。设备标识、页面及长度域按读取的模型检查。其他模型或硬件需要独立数据。任务字段为 device、rows、pages、ttft_ns 和 e2e_ns。用户只应指定可信本地程序。

- `servefold.replay_grid` 固定阶段用 step、hash、dense。指定整模费用后还可显式设置 `algorithm="factor"`。该选项限于单池、同步、线性 KV、DP1，使用 AISim 0.15.0 为 Qwen3-32B-FP8、H200 SXM、vLLM 0.34.0、TP2 提供的固定费用材料。需要用户的本地 AISim Python 环境、匹配费表、模型配置与空表清单，文件版本和摘要由 python/fees18.py 校验。安装包不包含外部 SDK 或其数据。该算法沿用模拟器的逐轮 binary64 毫秒钟，每次发布的 ns 时间戳单独舍入。切换到其他计费规则时必须重新比较。

- [holdout 与离线报告](holdout22.md) 使用随包预测及设备观测。research 的结果目录可以通过 `servefold report --run 目录 --out 结果.html` 核实产物清单并生成单文件报告。清单摘要用于检查完整性，可信根仍是用户保存的原始清单。
- public build 需要本机的指定格式公开基准表，query 要求模型、硬件和执行条件匹配，select 在现有观测里筛选。first 接受本机配对采集，运行前通过 `servefold first --help` 核对请求长度和首响应的单位。

- [decision](decision22.md) 审核独立封存的预测和实测。安装后可用 `sf/bin/servefold decision MANIFEST PREDICTED OBSERVED NEW_OUT`。逐人和分位 SLO 分开，预算只在同容量口径内比较。离线评估不需要 SSH 或设备登录。
- calibrate 接受本地授权的实机形状归档，generator 的 build 与 select 只覆盖成对等长请求的同步合批和串行选择。--first-ns 为第一条请求的首响应门槛。超出标定对象或提示长度范围，要以拒绝或模型给出的支持状态为准。
- experiments/application22 中的 study.py 需要合法取得的 Qwen B 完整公开轨迹。closed.py 的 rl 模式使用随包 Ouro 衍生样本，agent 模式需要事先转换的 WEKA 输入。使用原始 Parquet 时 prepare_agent.py 需要额外的 PyArrow 和 experiments/external/weka.py。causal.py 审核真实派发顺序、个体和资源首差，仅覆盖 attempt 0。安装包不提供设备原始日志、第三方系统、模型权重或外部费用数据。
- bin/sarathi22 为可选的无共享调度实验程序，输入为本项目的文本格式。默认拒绝部分预填充重启。preserve 保持生成目标，vidur 用于研究特定版本的重分类行为。执行这些操作不会调用外部模拟器。

## 多条件查询与分叉

原先的 explore 继续浏览本地比较结果。要在同一到达与网格上比较服务要求，用下列例子。首个指令把不同的时限与费用应用于给定候选，后续 query-index 读已保全的查询索引。budgets 读取租借文件。可通过 Python 中的 explore、budgets、QueryIndex 接口使用这些能力。

~~~sh
"$S" explore-grid --config "$P/examples/pick22/mixed.json" --out queries
"$S" budgets --config "$P/examples/pick22/lease.json" --out offers
"$S" query-index --help
~~~

[多个干预切点](sweep22.md) 包括正确恢复和对照。replay_grid 新增 native-direct、native-hash、native-dense、native-factor，仅限已有 H200 TP2、指定 AISim 版本和参数的 SOL 费用。需要已有的价格元数据、Parquet 和本机 pyarrow。禁止跨模型套用。程序不自动下载价格表。

## 生成、定价与多模型放置

[分叉、重放和回滚](spec22.md)使用独立示例。下列附加研究只读安装包配置，写入当前新目录。先生成部署选择再打开持出标签。价格索引的价格变化会改变 KV 路由，和固定执行的事后服务门槛复查分别使用。

~~~sh
"$S" price-grid --config "$P/examples/pick22/prices.json" --out prices
"$S" price-grid --index prices --queries "$P/examples/pick22/questions.json" --out answers.json
"$S" research --config "$P/examples/d22/pool-study.json" --out pools --html pools.html
"$S" speculate select "$P/examples/f22/spec-model.json" "$P/examples/f22/trap5.json" --out proposal.json
"$S" speculate judge proposal.json "$P/examples/f22/spec-labels.json"
~~~

speculate 的速度、输出一致性与时限可给出不同结论。先核对部署要求，再看后验标签。共享池使用独立模型队列和给定的合成设备及链路价格。

### 可选费用与副本上限

replay_grid 的 native-span、native-p、native-both 分别启用纯解码段推进、预填充费用复用、两项合用。与 native-direct 一样要求用户本地提供所有匹配的定价材料，仍交付每人的同组字段。不同到达、混合费用与状态变化会缩短可推进区间。不要把只在少数长解码段上测得的倍率用于其他负载。

price-grid 的 max_replicas 限定实际投入的最大副本数，价格域仅在此资源约束下有效。actor_bytes 限定相邻区域复用的额外内存，空间不足或离线回放费用时退回完整计算。若所有候选均不合格，保留无解。

## 跨窗共同配置与解码选择

~~~sh
S=$PWD/sf/bin/servefold
P=$PWD/sf/libexec/servefold
"$S" robust-grid --config "$P/examples/pick22/robust.json" --out robust
F=$P/examples/f22
"$S" decode-choice "$F/enable-model.json" "$F/enable-split-0.json" > choice.json
sf/bin/python -I - "$F" <<'PY'
from pathlib import Path
import json, sys
import servefold as sf
path=Path(sys.argv[1])
prediction=json.loads(Path("choice.json").read_bytes())
arms=json.loads((path/"enable-labels.json").read_bytes())["cases"]["split-0"]["arms"]
print(prediction["action"], {k:v["mean_ns"] for k,v in arms.items()})
profile=json.loads((path/"pipeline-profile.json").read_bytes())
run=sf.pipeline_forecast(profile, [[0,64,4,-1],[100000,128,2,-1]], 144)
print(run["records"])
PY
~~~

robust-grid 选择同一配置，逐窗检查时限与价格限制。各窗独立冷启，不能与连续缓存的结果混用。两种命令分别对应 Python 的 sf.robust_grid(plan, out) 和 sf.decode_choice(model, view)。仅有一个历史窗或所有历史窗都满足也不保证迁移窗通过。

decode-choice 只用已见队列，在指定的 Qwen3-8B 单卡配置上选择 0（普通）或 3（n-gram）。先保存预测，再读取实机结果。split-0 的实机均值分别约 383 和 129 ms。两个 7 页样例 cycle-7-12-5 和 trap-7-12-5 同长度，启用推测后的实机收益方向相反。对严格逐词一致的任务请使用普通解码。模型中只有首个请求可见的 table 例不能提前读取后继请求。

pipeline_forecast 的输入逐行给出到达 ns、提示词数、生成词数、私有前缀标记 -1。示例为两级同步流水、144 到 288 页的标定模型。按到达顺序提供数据，使用已有模型的相对时间预测。入轮、页回收和自由时钟误差会改变结果。另见[跨干预复用](reuse22.md)。

## 流水部署、KV 迁移与取消

~~~sh
S=$PWD/sf/bin/servefold
P=$PWD/sf/libexec/servefold
for task in stages fabric migration cancel; do
    "$S" research --config "$P/examples/d22/$task-study.json" --out "$task" --html "$task.html"
done
~~~

stages 比较两卡张量并行与双阶段流水，采用已标定的阶段费用和给定的 TP 预测。这份示例用了已经看过实测的页模型，适用于解释行为。其余三题在报告里分列发送、接收、注册、确认、可见与排空，含取消和同时到达竞争。传输完成后，目标端仍可能需要等待注册。

## 同一批请求只换顺序

~~~sh
S=$PWD/sf/bin/servefold
F=$PWD/sf/libexec/servefold/examples/f22
for task in pool30 pool31; do
    "$S" decode-choice --pool "$F/pool-model.json" "$F/$task.json" > "$task.json"
done
sf/bin/python -I - "$F" <<'PY'
import json, sys
from pathlib import Path
import servefold as sf
root=Path(sys.argv[1])
labels=json.loads((root/"pool-labels.json").read_bytes())["cases"]
for task in ("pool30","pool31"):
    choice=json.loads(Path(task+".json").read_bytes())
    times={k:v["mean_ns"] for k,v in labels[task]["arms"].items()}
    print(task,choice["action"],times)
model=json.loads((root/"kvready.json").read_bytes())
print(sf.kv_ready(model,[384,640],[0,0])["picks"])
PY
~~~

pool30 和 pool31 各有相同的六个请求，先入队的三个不同。前者选择宽 3，后者选择普通解码。SDK 用 sf.pool_choice(profile_path, view)，需要与示例一致的单池和已标定后缀。未见后缀回到原预测，超出容量或分块条件时查看 status。这个例子的结果不能外推给任意自然文本。

kv_ready 只模拟两条独立本机流和一个接收端，参数是两份对齐的 KV 长度和各自可发送的相对时刻 ns。总完成时间、加权时间与排空目标分别选择到达即处理或等两份齐备。

另见[直接读取公开负载](../experiments/workflow22/README.md)，支持 Qwen B、Ouro、WEKA 和 POLARIS。原始输入另备，后两种格式还需 PyArrow。

## 决策条件和已知误判

decode-choice --pool 可追加 `--joint-ns 100000000 100000000` 指定首词和末词时限，单位 ns，要求同一批至少 90% 的人同时满足。SDK 传 `limits_ns=(100000000,100000000)`。缺少实测时只能使用预测值。例如 pool30 固定首词 100 ms 后，预测末词 111.023894 ms 即可放行宽 3，实测需要 121.206714 ms。此区间内会误放。单请求最大验证长度超过池容量时仅考虑普通解码，普通也超出时拒绝。只要求长度用 length，要求 token 一致用 exact 或 suffix，后两者只考虑普通解码。

多模型共享池可使用 examples/d22/pool-study.json。examples/d22/pressure-study.json 对应独立的在线路由示例。真实轨迹需要自行准备。

同时比较标量、前缀、固定和自适应四种提案规则见[跨窗口解码决策](decoder-set22.md)。
