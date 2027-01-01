# 两组逐人时刻能否支持不同的最低卡数

运行已安装目录中的标准库工具。示例为两人合成数据，所有时间单位均为 ns。

```sh
python3 -I -B "$P/python/clockgap24.py" "$P/examples/clockgap24/small.json" --ttft-ns 375000000
```

先看 arm_order，然后看 arms 下的 best_observed_gpus 与 certified。示例 left 在 small 的平均首词延迟为 390 ms，right 为 370 ms。首人 left 还快 10 ms。375 ms 下最低卡数分别为 4 和 2。right 未跑 large，因其卡数高于已知可行配置，最低卡数依然可证。different_minima 的闭区间为 [370000000,389999999]。paired 的首差按到达时刻、字符串 ID 排序，同人达标翻转见 only_left_good 和 only_right_good。

输入为 ServeFold.clockgap/1。gpus 列出事先固定的所有候选及卡数，min_goodput_rps 是正整数。runs 有且仅有两个具名对象，各自按原执行次序列已测候选，每格给出同一开环人群的全量成功记录。每行依次为唯一字符串 ID、原点归零的发送时刻、首次准入、首词、完成、复用 token、再准入次数、零起 worker。ID 与发送时刻必须跨格一致，行序可不同。生产者还须核实长度、输入内容、价表和旋钮相同。此格式用于完整排空、无删失的记录。

每格须同时满足全体平均首词延迟不超过门限和按排空时间折算的达标人数速率不低于最低值。按整数纳秒从总延迟向上取整，速率要求的人数 k 也向上取整。两条要求的临界值取均值门槛和第 k 小延迟的较大者。若 k 大于总人数则该格永远不可行。未测格保留为 not_run。存在可能更便宜的未测配置时，certified 为 false，unresolved 给出阻碍。全部测完无解时卡数为 null。只对双方都能证明有解且最低卡数不同的区间报告 different_minima。

输出 kind=rescore 表示按已有事件再计分。投影到其他门限时，真实搜索器可能改变执行次序或提前停止。原生搜索行为和耗时需由对应工具独立记录。
