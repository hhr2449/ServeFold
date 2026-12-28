# 按预算研究一次在线决策

在已安装的 Linux 环境下，进入含 sf 的目录。以下两行用统一入口先计算两个候选，再由 Python 继续其余候选和干预。两次都指向同一个结果目录。

~~~sh
cp -r sf/libexec/servefold/examples .
./sf/bin/servefold research --config examples/research22/online.json --out result --max-new 2
./sf/bin/python -I -c 'import servefold as s; print(s.research("examples/research22/online.json",out="result",resume=True)["result"])'
./sf/bin/servefold explore result/online --port 0
~~~

一次跑完时去掉 --max-new 2 并省略第二步。每条路径相对声明它的配置文件。研究配置引用一份[在线策略研究](study20.md)，可用 trace 指定该次实际输入。仅使用已审阅的可信 Python 策略。两次运行要求版本、策略、轨迹和时钟一致。每个候选的清单及数据摘要在重用时核对。部分结果不产生选型。

查看 index22.json 中的 result。先要求同一请求通过约定时限，再按每个候选的 max_gpus、max_gpu_ns 和 max_cost 筛选，各限制可省略且等号通过。gpu_ns 取副本数乘本次服务时段，费用按 gpu_hour_cost 计算，使用有理数比较。objective 取 joint 最大化联合达标人数，也可设 p90_e2e_ns、gpu_ns 或 cost 取最小。并列保留 ties，selected 只在唯一最优时有值。online/study.json 保留既有 p90 优先的单独决策。服务预算不限制 CPU 实验运行秒数。

检查 intervention 中 same 和 alternate，确认强制选原机后无变化，再读取改派的首次动作、首次后继提议变化与受损请求。资源占用和延迟都是给定时钟的模拟输出。

## 研究 PD 路由、预算与一次强制改派

下面的研究只使用随包文件。建议在 Linux 本地文件系统中操作，WSL 用户可选家目录。输出目录若位于 Windows 挂载盘，文件占用可能阻止结果目录重命名。保留未完成的工作目录和错误记录，确认没有进程正在写入后才恢复。

~~~sh
S=$PWD/sf/bin/servefold
P=$PWD/sf/libexec/servefold
"$S" research --config "$P/examples/research22/paired.json" --out joint --max-new 1
"$S" research --config "$P/examples/research22/paired.json" --out joint --resume
~~~

配置中的 study 引用相对于本文件的研究声明。impact 指定原策略 delayed 下请求 1 的第 0 次尝试，强制改派到预填充实例 1。三策略研究先按卡数、页数、费用和每一个目标的身份核对同题性。全部目标合格、没有失败、没有强制动作的候选，按费用再按排空时间从小到大选。不同费率或工作负载不可直接比较，并列不强选。示例中三者各有 10 项成功目标、费用 96000 个纳单位，均在 1200 ns 排空。selected 为空。

|结果文件|阅读方法|
|---|---|
|research.lock.json、index22.json|输入与软件版本锁、结果索引和关键产物的 SHA-256。复核更新前先保留原件。|
|deployment.json|各策略的可用性和拒选原因。单项失败见对应策略的 results 目录。|
|fork.json|按请求和尝试号记录改派点、实际生效的目标、各表首次不同的行、逐请求得到或失去的目标。|
|replay.json、equivalence.json|从头执行的完整对照及逐件核对。存储开销由 retention_differences 另列。|

示例中只有一处强制决策。后续全部由各自的新状态演化。比较同一请求时，要按 ID 和尝试号对齐。派发顺序会变。affected 指完成状态或完成时刻变化，不能据此推断每条资源记录都改变。查看 first_per_table 的 decisions、resources 和 responses，再看 fork.json 的原始行。某表的序号变化本身无法说明多做了工作。

将 paired.json 换为 benefit.json、harm.json 或 retry.json，并分别使用新的输出目录。前两题在双目标中分别改善和恶化一项。第三题只改第二次尝试，原来完成的请求超时。这些例题没有报价，决策保留 unpriced。不要把反事实当作可部署的自由策略。恢复时外层核对声明、冻结输入和实际改派点，子研究核对程序和已交付输出。遇到绑定不一致请检查原始输入或换一个新结果目录。

弹性实例研究的 GPU 时长按每代的创建至排空计算，未排空的截至观测期末。max_gpus 对同时占用的峰值生效。generation 数与 GPU 数分列。
