# 不重跑，检查调整时限要不要加卡

从 [sweep23](sweep23.md) 的完整研究目录读取所有已执行候选。下面在安装目录 sf 的上一级执行，首行实验只需做一次。已有研究时直接把 pools 换成它的目录。

~~~bash
P="$PWD/sf/libexec/servefold"
"$PWD/sf/bin/servefold" sweep23 "$P/examples/sweep23/config.json" pools
python3 -I -B "$P/python/frontier23.py" pools --through loose
python3 -I -B "$P/python/frontier23.py" pools
python3 -I -B "$P/python/frontier23.py" pools --min-goodput-rps 1
~~~

目标是固定原输入、时钟、候选空间和 TP，在每个正整数平均首词门槛下求最低卡数。结果只给最低卡数，若需在同卡方案间排序，用 sweep23 的 min_gpus 查询。原搜索的 max_gpus 和时限不自动带入这次查询。--min-goodput-rps 给定最低每秒达标请求数，默认不限制。按 search.json 的候选全集求解。

- intervals 每段含两端，through_ns 为空表示此后不再变化。minimum_cards 表示最低卡数已确定，infeasible 表示所有候选都不满足。unresolved 表示缺测会改变答案，known_upper_gpus 是已有可行配置的卡数上界，空值表示尚未找到可行配置。
- --through loose 只使用直到 loose 查询为止执行的格子。早停的高卡数候选列在 unknown。即使同一目录已留存后续补测，也不会用于该段结论。样例只读首问时，15 ms 仍未决，读完全部问题可确定需要两卡。
- 单格门槛取平均首词向上取整和第 k 快首词二者的最大值。k 为最低每秒请求数乘以排空秒数向上取整，k 超过总人数即无法满足。此处逐人只约束首词。与首末词双约束的任务分开。
- 保留原 search.json、input/trace.csv、input/ids.csv 和已执行的逐人表。工具核对原收据中的表摘要，输出本次使用的收据摘要。无需原始数据路径、模型或报价文件。使用前确认 search.json 来自所需那次研究。该工具不重建未执行的行。
