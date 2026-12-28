# 多切点干预与反事实

在同一个 PD 进程里运行一个未改派基线，然后各自改变一次派发。每一行都以原始基线为起点，可以混合不同逻辑请求、不同重试号及同一切点的不同目标。每次仍由模拟器生成后续队列、工具回执、传输、提交和计费。强制动作仅用于因果研究。部署候选应从相同输入上的无覆盖策略中选择。

假设 Linux 安装目录是当前目录的 sf，输出放在新建的独立目录。Ouro 输入可从安装版的 examples/ouro.kvt 取得。SDK 为标准库 Python。

```bash
S="$PWD/sf"
P="$S/libexec/servefold"
sdk() { "$S/bin/python" -I -B "$P/python/intervene22.py" "$@"; }
"$S/bin/python" -I -B "$P/examples/v21/sweep_inputs22.py" "$P/examples/ouro.kvt" in
sdk sweep run in/study.json live in/late.plan share fork
sdk sweep run in/study.json live in/late.plan warm control
sdk sweep compare fork control
sdk sweep impact fork 1
sdk sweep report fork
sdk sweep restore fork 1 chosen
```

命令列表为无表头文本。每行以空格分隔逻辑 id、从零计数的尝试号、目标 P 实例。不得重复三元组。所有切点都必须由基线实际派发，编号从 1 开始，base 是无覆盖臂。使用 builtin 路由和完整逐步生成输出。输入包含实际到达、长度与共享段，另加合成的工具重试和子请求。子项在前置工具成功后才提交，lookup 只用可见提示与已提交序列提出草稿。

|方式|每个候选的起点|存储|
|---|---|---|
|cold|从输入重建初始状态|完整|
|warm|从首个事件之前的内存副本重算|共享初始化表头|
|copy|从待派发请求的状态副本重算|复制前缀|
|share|从待派发请求的状态副本重算|共享前缀，单独写后缀|
|deep|同 share，另深复制离线回复表|共享前缀，单独写后缀|

**读结果**　先查 impact 的 pending 和 sample_ns，核对目标逻辑号、尝试号、物理号、发送时刻和采样时刻。active 为假时，该臂仅覆盖了原提案。assigned_load 取实际获派的机器。effects 按逻辑号列出不同的结果或结束时间。first 给出逐表首个不同字节以及两条记录。物理命令和资源表按各自记录顺序输出，共享链路的结束时刻要在命令退役后才知道。授权窗口内的内部状态应以实际事件顺序核对。所有时间都是模拟纳秒，宿主时间字段带有 wall 或 cpu 标记。

**保存与恢复**　保留输出目录整体。receipt.json 绑定 SDK、程序、输入、活动范围和结果文件。report 和 compare 只读。restore 在新的目录物化选定一臂的全部逻辑文件，包括由基线提供的前缀，不会启动模拟。不要直接把 native 下的数值目录当成完整结果。原件已变、报告缺失或没有成功回执时，保留诊断。分步运行及可暂停的单点完整双路研究使用 paired、paired-resume 和 paired-read。

**有延迟的多父依赖**　jobs.pd 定主父，rules.flow 的 edge 补其他父项。lag PARENT CHILD NS 声明一条已存在的普通依赖边的额外等待，未声明时为零。全部父项完成后，子项最早到达为所有父端实际完成时刻加各自延迟的最大值，再加其公共等待。工具重试或取消会改变实际完成时刻。公开 WEKA 的 G 输入归档可用 examples/v21/lag22.py 生成含六父汇合的输入和 both.plan。按 lags.csv 的 bound_ns 找出决定到达的边，nodes.csv 的 last_parent 记录最后结束的父项，二者可能不同。
