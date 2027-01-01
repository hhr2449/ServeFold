# 从已交付的 POLARIS 结果选固定配置

把多个独立训练步按时间顺序交给同目录的 cohort23.py。每个参数是一次 workflow.py polaris 的结果目录。原始 Parquet 和执行器不再需要。保留 timing.json、decision.json、ids.csv 和所有 c*/requests.common.csv、c*/decisions.common.csv。使用 Python 3.11 或更高版本。

~~~sh
python3 -I "$P/experiments/workflow22/cohort23.py" step-a step-b step-c --lock 2 --out combined.json
~~~

各目录必须来自同一引擎、版本、读取器和工作流选项，候选次序、逻辑通道和时限完全相同。按同一文件摘要和组序号拒绝重叠窗口。程序核对每份决策及输入身份和交付表的 SHA，逐人重算父组释放、派发、时钟、工作量、同人联合达标、费用和最近秩 p90。它信任用户给的工作流收据，无法用这几份表验证被替换的原始语料或重建所有内部事件。

all.pooled 按所有窗口实际人数合并求 95% 等指定要求，all.each 要求每一窗都通过，均先按总副本纳秒再按全体 p90 和原顺序择优。无解为 null。--lock 2 在读取第三窗前锁定前两窗的选择。transfer 展示原选择、验证窗事后最优与原选择成败，margin 是达标人数减所需人数。failures 中的 witness 是按原文件行序首次用尽容许失败数之后的那个人，source_row 从零开始。该行是人数证据，不能据此认定该人是全局退化的原因。

安装版可直接使用 `"$S" cohort23 step-a step-b step-c --lock 2 --out combined.json`，SDK 用 `servefold.cohort23(["step-a","step-b","step-c"],lock=2)`。加 --lock 后，终端的 locked 是开发阶段固定选择，transfer 是后续状态，hindsight 对应归档中 all 的事后结果。无 --lock 时终端直接报告所给各窗的统一选择。
