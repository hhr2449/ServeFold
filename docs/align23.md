# 从实测时间定位双副本调度首差

使用安装树内的 `examples/j1_23/observed`。例如在新目录中运行

```sh
S=/absolute/path/to/sf/bin/servefold
P=/absolute/path/to/sf/libexec/servefold
"$S" align23 "$P/examples/j1_23/observed/strict.json" strict
"$S" align23 "$P/examples/j1_23/observed/study.json" shared
```

两个方案只差 `batch_alias`。strict 的第一个偏差发生于 285997617 ns，副本 0 对 9 号授予 189 个位置，实测起点为 128，回放从 0 开始。shared 的 24 次派发、93 步、438 项授予和 24 条请求记录全部一致。返回 `status=match` 表示在给定时刻下的行为一致，`different` 把第一个偏差写在 `first_difference`。计数只覆盖此前完整对齐的记录，`checked.jsonl` 加上首个不同项后截止。输出目录必须全新。SDK 模块 `align23.run(config,out)` 使用相同的相对路径规则。

**观测条件。** 双 4090，各一套 Qwen3-8B BF16、vLLM 0.31.0 同步调度，16 位置一页，B12、Q384，144 或 288 页，提示加输出最多 2048，关闭取消、转移。随附样例来自 stream4-pin 合成工作负载，两个副本各 288 页，第 2 号指定到副本 1。采集原件 SHA256 为 b0e15aafcaaf981a8dce8cd65b3cf41b56fae5bea3ba689b13226bb07c38a5fe。只带相对时间和计数，前八个完整页的相同整数标签表示相同块。所有时间为相对窗口起点的整数纳秒，所有 id 按物理行从 0 开始。

**如何换成自己的记录。** 配置列出 trace、clock、observed 三个相对文件，另有 pages、route、batch_alias 和可选 override。route 可选 rr、least、kv。轨迹 trace.csv 使用 J1 外部输入格式。时序 edges.json 是按真实执行顺序排列的数组，每项为 `[t,动作,编号,ack]`。s 表示派发，q 表示在工作进程入队完毕，编号是请求 id。b 表示开步，e 表示返回，编号是副本号。只在 e 上填该步报告抵达发送者的绝对时刻 ack，其余填 0。相同时间依照数组顺序，已到达的报告在下一次派发前应用。

程序根据 s 在发送时重新提名并执行指定干预，直至 q 才进入实际工作队列。程序以 b 触发本地调度，以 e 触发计算完成与发布。每步候选授予、页引用、抢占、完成和待消费报告由 J1 自行维护。原生程序只接收规范输入、上述时序和运行参数。退出后 Python 才读取 observed.json 比较。该文件按时序给出 s、b、e 的实测字段，最后附按请求号排列的 r 结果。s 的 active、visible 分别为两个副本的未完成数和前缀页深度。b 的 grants 按实际授予次序记录 `[请求号,授予数,起始游标,此前输出数]`，victims 为递增的受害者号。b 和 e 的 free 分别是开步后与返回后的可分配页数。r 的 hit 是累计命中位置，first 和 finish 是绝对返回时刻。字段名和顺序以样例为准。

这是一次对调度行为的核对。使用测得的帧边界会移除时钟预测误差，不能据此评价时延预测、词元内容一致性或新的部署策略。首差后原有时刻可能不再适用。要用同一版本独立预测可比较 paired23 的结果。
