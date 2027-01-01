# 从双副本批记录重建步价

P 指向安装版 libexec/servefold。原 SDK 的 tp1-4090 保持包内默认表。要把真实同步批次转成与原生 j1_23 可选价格参数相同格式的表，在新目录运行以下命令。

~~~sh
python3 -I "$P/python/fitclock23.py" "$P/examples/f23" "$P/examples/f23/training.csv" my-clock
cmp my-clock/tp1.txt "$P/examples/f23/adapt.txt"
~~~

也可在 Python 模块中调用 fit(root,frames,dest)。输出 tp1.txt 与 tp1-domain.json，后者记录父表、CSV 和新表摘要，以及各卡支撑点和缩放。命令中的 1414 行来自开发四个压力窗和四人窗，去掉暖机和指定改派。没有留出或干预观测。输出表和设备排序不应更换。

自备 CSV 每行是真实一步。k 为设备序号 0 或 1，对应父表中的 aliases 顺序。tokens 为步内总位置数，decode 为只有一个新位置且曾产出响应的请求数，batch 为请求数。compute 为进入引擎步到返回的纳秒时长，busy_gap 为上一步后仍有未完成请求时到本步的间隔，否则记零。它不包含等待新到达的空闲。采集时仅送同样的双 4090、vLLM 0.31.0、Qwen3-8B BF16、TP1 同步、B12 Q384 P16、2048 上下文与 144/288 可用页工作模式。CSV 不能单独验证引擎或硬件身份。

按卡把 compute + busy_gap 计一次。纯预填充按位置数分桶，至少 5 条取中位，分段线性插值，超端夹取最近价。随包支撑为 208 和 384，短于 208 的价格是端点近似。纯解码与混合批分别乘历史同形表的实付比中位数，保留历史宽度曲线。混合步不再另收一次解码费。使用修订表是否更好见 paired23.md 的同标定简单对照。

## 导入前看适用范围

~~~sh
X="$P/examples/f23"
python3 -I "$P/python/fitclock23.py" "$X" "$X/training.csv" --environment "$X/training-machine.json" --inspect
python3 -I "$P/python/fitclock23.py" "$X" "$X/tp2-144.csv" --environment "$X/tp2-machine.json" --inspect
python3 -I "$P/python/fitclock23.py" "$X" "$X/training.csv" calibrated --environment "$X/training-machine.json"
~~~

--inspect 只读，报告原 tp1.txt 对新批次的适用范围。也可用已安装的 fitclock23 子命令。SDK 的 fit(root,frames,dest,environment) 最后一项可传环境 JSON 路径。实际生成时，若提供的环境与原表不符则在创建目标目录前报错。旧调用未提供声明仍可生成，input_review.environment 标成 unverified。declared_match 只表示申报和摘要符合，采集身份由数据提供者负责。

自备输入按 training-machine.json 提供真实元数据。frames 填 CSV 原始字节的 SHA-256 十六进制，换行变化后也需更新。aliases 是两个工作进程按原表卡序的匿名设备标识。设备更换、调换顺序、单位、模型、并行方式、版本或调度设置不同都会在 differences 中列出。pages 填本次实际可用页数的非空列表，允许 144 和 288 的子集。环境不匹配时应使用对应执行方式的原始计时做新标定。不得把异步重叠的多个调用当作串行价格。别名和卡型相同也无法推断当前运行频率、后台干扰或热身状态。

parent_rows 按行计，busy_ns 按这些行实测的 compute 与 busy_gap 之和计。shape_seen 表示卡序、总位置、解码数和批人数四列都见过。width_only 表示原生价格索引相同，但四列组合未见。interpolated 发生于同卡同阶段两个已知宽度之间，clipped 取区间外的最近端点。examples 给出第一例在 CSV 中的行号。上下文长度和注意力工作量未写入这四列。以上描述的是修订前父表的观测支撑，不能保证时延误差。

第一条的 1414 行依次有 1235、37、116、26 行。第二条是既有 TP2 实机 code37271 的 144 页条件。199 行中 181 行四列都见过，但两个进程共同执行同一模型，tensor_parallel_size 为 2。检查返回 mismatch。若忽略这个差别，用父表第一卡价格套实际授予，预计 24 人中有 23 人达标，实际只有 19 人，要求 22 人。这里沿用该旧任务首词 900 ms、末词 1400 ms 的合同，条件重放只作归因。

## 检查已有 j1 模拟目录

若已有 [phase23](phase23.md) 的 phase-run 目录，直接运行后两条。也可将第二个路径替换为有 clock.json 和 batches.csv 的 tp1-4090 结果目录。

~~~sh
"$S" experiment --config "$P/examples/f23/phase.json" --out phase-run
"$S" fitclock23 "$P/examples/f23" phase-run/w0/cells/hot144 --inspect
"$S" fitclock23 "$P/examples/f23" phase-run/w0/alternate --inspect
~~~

这个入口先核价格表、步时长和原始分桶，再把四列相同的批细分。all_coordinates 还要求解码历史位置总和 context、预填充注意力位置对总和 pairs 在同一条训练记录里同时相等。shape_only 表示四列见过，但没有这组联合上下文。六列也是聚合量。查看 examples 的 line、instance、start_ns 与 training_count 可定位首例。charged_ns 是每步模拟占用的总和，跨两卡会重叠。它不等于窗口排空时间。

hot144 有 54 步，原价格索引见过 50 步，其中 48 步为 shape_only，2 步为 all_coordinates。另外 2 步插值，2 步取端点，第一例是卡 1 的 224 位置纯预填充。alternate 有 54 步，其中 17 步六列见过。比较时须单独看达标、计费和支撑范围。模拟结果目录不能传给训练，也不能挂实机声明。

从实际批次生成价格后，用 [paired23](paired23.md) 的 --candidate calibrated 在已归档的双副本题上回顾。calibration 中每卡的 pure.below_five 列出样本不足五次、没有形成价格锚点的宽度。input_review.declared_pages 保留实际修订时的页档，和父表支持的页档分开。
