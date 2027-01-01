# 双副本设备选择与零改派

安装后令 P 指向 libexec/servefold。Linux CPU 与 Python 3.10+ 即可。

~~~sh
python3 "$P/python/paired23.py" "$P/examples/f23" --group contrast > contrast.json
python3 "$P/python/paired23.py" "$P/examples/f23" --group holdout > holdout.json
~~~

paired.json 提供应答长度、到达、前缀键及提名路径摘要。每个请求给定 [到达 ns，提示长度，输出长度，共享键]。每个键有 8 个完整的 16 位置页，尾部私有。脚本在临时目录生成 KVT1，调用安装版 j1_23 原生程序及其 parameters 接口，关转移，使用 144 或 288 页、B12 Q384、双 TP1。对每条候选重建副本、命中、计算、抢占、首词、完成六列的路径摘要，须与 C06+D03e 封存结果相同，再打开 paired-results.json 计分。若更改默认事件语义，摘要差异会显式报错。原生表经第三个路径参数传入，SDK 常规 tp1-4090 仍使用 tp1.txt。

实机为同机双 4090、Qwen3-8B BF16、vLLM 0.31.0、同步调度，每个副本独立引擎和缓存，上报后路由器才看到变化。合成 token，固定输出长度。紧凑实测按以上六列存 rows，首词与完成是窗口相对时点，tokens 是完整输出数组的 SHA-256，wall 是窗口起点至控制器收齐消息的时长。表中只保存必要的派生观测。原始采集及封存摘要保留在 paired.json。两组不能相加宣称独立机器数量。

## 比较方法

adapt 对每卡纯预填充使用当前开发窗 208 和 384 两个有至少五条观测的支撑点，短于 208 时夹取端点。解码和混合沿用历史曲线乘当前同类实付与预测比值的中位数。adapt-coverage.json 记录支撑和次数。pooled 用同样的历史与开发非暖机、非改派数据，逐卡仅按总位置数取中位并插值。stage 是冻结的历史分段价。固定策略中 kv 优先最长可见前缀再最短队，least 按未完成数，rr 轮询，pin 指定 2 号在 KV 上改派一次，其后继续按反馈路由。固定榜按四个开发压力窗总失败人数排序，pin、least、rr、kv 各为 34、36、39、40。各固定策略限两臂时按此顺序补第一个不同项。

首词 ≤300 ms 且末词 ≤900 ms 算个人达标，至少九成才可部署。按失败人数、平均末词、计算位置数、KV/least/RR/pin 顺序破平。summary 中斜线后的 0、1、2 为打开实测标签的臂数。0 时模型自行部署或拒绝，固定策略直接部署。1 和 2 时在提名的对应实测臂中重新选。每臂真实只采一次，所有方法复用这些行。best 是排名第一计数，deploy 是包含拒绝的严格选择计数，unsafe 是错误上线，miss 是误拒，extra_fail 为额外失败人数。平均末词遗憾取 regret_sum_ns / equal_fail，只对失败人数相同的窗计。checked_wall_ns 为实际核准的窗口时长之和，不含装载和预热。

- contrast 的四个六人窗里，16 个候选全都可行。每窗预算一臂，adapt 3/4，pooled 2/4，固定 pin 2/4，least 0/4。预算二臂，两个预测器拿到相同候选集合，均 4/4。唯一 adapt 排错的 backlog 中两臂派发、命中、计算和输出相同。sham 是显式 2→0 零改派，非选优候选，夹住 pin 并交换先后。零改派四窗匹配，正式改派在四窗共有五对输出不同。mean_finish_delta_ns 以正常 KV 为基准，负值表示较早，分为本人、其余、全员。实际时差包含批形状、生成内容和计时变化，四窗均未通过全窗同词条件。
- holdout 的六窗只有 edge 存在合格策略。预算零臂，adapt 选对第一 4/6，部署 6/6。pooled 为 5/6 和 6/6。旧 stage 为 4/6 和 4/6。看部署时需同时看拒绝与真实可行数。

## 把自己导出的钟代入同一考题

~~~sh
X="$P/examples/f23"
"$S" fitclock23 "$X" "$X/training.csv" my-clock --environment "$X/training-machine.json"
"$S" paired23 "$X" --group holdout --candidate my-clock > my-score.json
~~~

已有 [拟合输出](fitclock23.md) 时直接使用最后一条。SDK 可用 paired23(root, group, candidate=目录路径)。带 --candidate 只跑新钟和固定对照，核对表摘要、父表和工作进程顺序，保留原观测绑定。原始三种提名及封存核验仍用不带该选项的入口。默认 j1 模型不会改变。

自带候选以 retrospective 标识。candidate.profile 和 training 分别给表与输入摘要。same_forecast 列出在本组所有逐人路径字段都与新钟相等的原方法，空表表示没有。environment 是声明核对状态，declared_pages 表示用于修订的可用页数，outside_training_pages 给出未见页档窗口。没有可核页数时返回 null。pure 逐卡分开列出达到五次的 anchors 和样本不足的 below_five。看 windows 下 estimated 与 actual 的失败人数、均值及实付位置，再看 proposals.candidate 的零、一、两次核准。用户可自行替换训练 CSV 和环境声明。已公布的设备窗口仅可用来回顾，不能作为新盲测。
