# 同时比较四条在线规则

在 Linux x86-64 的空目录安装用户包后执行下列命令。只需 Python 3、venv 与安装器。若候选尚未包含本例，可将 decoder_set22.py 单文件放在当前目录，令脚本变量指向它。运行时使用安装环境的 Python。每次研究用新的输出目录。

```bash
set -eu
python3 -I -B ServeFold.pyz sf
PY="$PWD/sf/bin/python"
P="$PWD/sf/libexec/servefold"
SCRIPT="$P/examples/pick22/decoder_set22.py"
"$PY" -I -B "$SCRIPT" --example input
"$PY" -I -B "$P/python/intervene22.py" run input/study.json trial
"$PY" -I -B "$SCRIPT" trial > decision.json
```

内置例中五个请求含工具超时、重试与后继。四条规则均完成，共同选择 adaptive，排空 52.452078 ms，费用 367164546 纳单位。用户如有另外的已完成目录，可用一次调用比较多个窗口。

```bash
"$PY" -I -B "$SCRIPT" run1 run2 run3 > joint.json
```

每个目录包含同一份冻结研究的 scalar、prefix、fixed、adaptive 四条普通执行结果。每次尝试以 plan 和 ngram 表明规则，四份 steps 只允许 ngram 的规则名不同。四臂价格和部署配置一致。不同窗口可使用不同内容、到达、价格及限额。必须用同一干预包和原生程序，重复输入同一冻结研究会报错。

- 入口使用已安装 SDK 的 intervene 和 decoder 比较。验证计费、提示、实际提交内容、工具和后继，检查逐词参考在三对中一致。实际未提出草稿的规则仍保留为候选。输入身份变化、强制干预、目标带或实际任务发生变化均不能参与排序。
- windows 列各窗研究摘要与每臂成本、实际生成、违约根及排除原因。overall 需在所有窗口满足预算与时限。by_draft_ns 只要求在各自草稿单价的所有窗口满足，适合可按价格提前换策略的场景。
- scores 的三项按顺序比较。先对每个窗口计算该规则比当窗最低合格费用多花多少，取其中最大值。相同时再看总费用、总排空纳秒。按所有窗口等权计入总量。无共同可行规则时返回 no_common_eligible_rule，全相等时返回 tie。两者的 selected 都为空。
- 该结果只覆盖已执行的四规则和传入窗口。部署时使用者应先确定价格是否可见、是否允许逐价调整。未来窗口仍需独立检验。
