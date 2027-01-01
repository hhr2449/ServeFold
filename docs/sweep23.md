# 静态轮询副本的配置搜索

用离线包中的示例运行。以下在安装目录 sf 的上一级执行，输出须是新目录。

~~~sh
P="$PWD/sf/libexec/servefold"
"$PWD/sf/bin/servefold" sweep23 "$P/examples/sweep23/config.json" result
~~~

Python 调用 `servefold.sweep23(config,out)`。以 trace 指向相对配置的 CSV，或设置 format 为 qwen-b 并给完整 Qwen B 原件。start 与 limit 为起点和行数。首行时间归零，间隔先按 speed 正整数倍加速，再乘 stretch 正整数。input/ids.csv 保留原身份，逐格 CSV 的 id 是归一化窗口的局部物理编号。

## 搜索怎样停

提供 replicas（1 到 4）、batches、budgets 三个数组，候选为三者的笛卡尔积。pages 是每个副本的可用 16 位置页数。每人落点按局部编号对副本数取余。所有副本独立、同构，每个副本使用 tp 张卡。矩阵中任一副本必须分到请求，每个请求单独可容纳。位置不足、超出整模支持或输出不完整时中止。

queries 按写入次序执行，以下规则可独立使用。

- min_gpus 要求提供 ttft_ns。卡数由低到高，同一档全测完再跳过卡数严格较高的档，exhaustive 设为 true 可要求全表。最低卡数相同先比首词过线者的输出词数除以总时长，越大越好，再取平均完成时延更短者。
- throughput_per_gpu 在预算内找每卡每秒输出最多的配置。总时长从第一人发起到最后一人结束。同分全保留。
- max_gpus 限制总卡数。ttft_ns 约束全体平均首词，同时按同一阈值逐人计算达标人数。min_goodput_rps 为每秒达标请求数的正整数下限。没有设置首词门槛时所有完成请求都计入。
- search.json 逐次标识 execute、reuse、not_run。复用仅在一次调用内，从完全相同的物理方案逐人记录重算新门槛。not_run 是卡数超界或已有更省卡方案，无测量结果。

示例首次搜索选 r1-b4-q256，新执行 4 个配置，另 4 个不必执行。加严后复用 4 个，再执行 4 个，选 r2-b4-q256。第三问以全表选择每卡吞吐最高者，复用 8 个，选 r1-b4-q256。

## 计时范围

默认使用 replay22 同步固定阶段钟，不需要第三方 Python 库。tp 在此只计资源。提供 fees 字段时，值是相对配置文件的整模价格清单 fees.tsv 路径。只接受原有 replay22 的 Qwen3-32B-FP8 H200 TP2 配套公开数据、完整上下文不超过 40960。需准备 parquet、metadata、模型配置与能加载 PyArrow 的本地 Python 环境，此时可直接执行 `python3 -I "$P/python/sweep23.py" CONFIG OUTPUT`。不自动下载价格。所有选择以轨迹及仿真合同为准。
