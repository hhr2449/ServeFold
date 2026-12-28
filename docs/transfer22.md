# 用一次研究选择副本数和路由策略

适用于按实际行序到达的单模型同质副本，使用多个独立冷启动窗口。按声明顺序遍历副本数量与候选策略。决策只从第一个窗口产生，冻结后才导入其余窗口。要验证连续缓存演化，请另行使用一段连续的输入。

## 先用离线 CSV 完成一次单点改派

空目录下执行下列命令。除安装器、Linux x86-64 与本机 Python 3 的标准库和 venv 外，无其他输入。自带两窗是合成的 12 条原始请求，每窗 6 人。数据行和窗口从 0 起算，表头不计。先独立导入第二个窗口定位目标，研究命令仍读完整原始 CSV。

~~~sh
python3 -I /path/to/ServeFold.pyz sf
S=$PWD/sf/bin/servefold
R=$PWD/sf/libexec/servefold/examples/research22
"$S" ingest "$R/two-windows.csv" --format csv --start 6 --limit 6 --out located
cat located/ids.csv
"$S" research --config "$R/two-windows.json" --trace "$R/two-windows.csv" --out demo --html demo.html > result.json
sf/bin/python -I - <<'PY'
import json
from pathlib import Path
data=json.loads(Path("result.json").read_bytes())["result"]
print(data["targets"])
for w in data["windows"]:
    for c in w["rows"]:
        print(w["window"],c["candidate"],c["good"],c["needed"],c["requests"],c["feasible"])
PY
~~~

在 located/ids.csv 找到 beta-00。它是原始第 6 行、窗口 w1 的局部编号 0。w0 的编号 0 是 alpha-00。two-windows.json 只在 w1 的双副本 least 策略把 beta-00 指派给实例 1。结果中 targets 绑定原 CSV 和 ids.csv 的摘要、原始请求 ID、原始行、原始到达、策略、副本数和局部编号。只有 demo/w1/m2/control 有控制文件。same 固定原动作，alternate 执行改派，后续调度重新在线计算。对照结果在 alternate-diff/impact.csv。demo.html 可离线打开。每窗要求同一批至少 5 人同时满足首词 10 ms 和末词 20 ms，表中分项与联合分别列出。跨窗成本取每窗都合格者的卡时总和乘统一单卡时价。

## 怎么指定请求

requests.csv 按执行结果写出，行序可能和输入不同。请在同一个窗口中用 id 关联该窗 input/ids.csv，再取 external_id、source_row 和 source_arrival_ns。不要把两个文件的第几行当作同一请求。

原始 CSV 和配置请使用 UTF-8。配置中同一对象内的键只能出现一次，包括 window。

原始输入按行切窗，区间不得重叠。归零后的两窗即使具有完全相同的到达间隔、长度和前缀，也可能是不同人群。transfer 会在 cross/windows.json 的 populations 记录每窗原始文件、起始行、人数、身份表和模拟输入的摘要。单独使用 windows 比较现成研究时缺少这些原始身份，仍拒绝给相同模拟输入取不同的窗口名。

- 单点改派使用 intervention.window，比如 "w1" 或整数 1。再给 case、replicas、instance 和 external_id 字符串或 source_row 整数。也能按局部 id 选择。所有写入的定位字段必须匹配 ids.csv 的同一行，否则停止。建议同时写原始 ID 和行号，防止换数据后改到另一个人。只改窗口目标时，请先检查新位置的原派发实例。
- 每窗独立改派须显式指定 `"scope":"each_window"`，不能再给 window、external_id 或 source_row。此时同一局部 id 表示各窗相同位置，分别对应不同原始人。示例 qwen.json 和 budget.json 显式选择此模式。若选择 first_visible=true，就在目标窗口内定位首次可见前缀，程序选择另一实例。不能同时指定请求或实例。
- 没有选择作用范围的早期配置会被拒绝。历史索引和原始观测可继续查阅。旧版若对多窗使用相同局部 id，应逐窗看成独立动作。不得合并成某一请求跨窗延续的结果。

## 从完整的公开 Qwen B 开始

在安装目录 sf 的上级执行。QWEN 指向已取得的完整 Qwen Bailian B JSONL，16-token 页，输入 SHA256 为 68e3f98e2d601d60d0abf4b89bc8a3654372abab7b1cde6373a13d0054379d59。来源和转换合同见 [ingest](ingest20.md)。全流程使用随包程序和 Python 标准库。输入本身不随包提供。

~~~sh
S=$PWD/sf/bin/servefold
P=$PWD/sf/libexec/servefold
PLAN=$P/examples/research22/qwen.json
"$S" research --config "$PLAN" --trace "$QWEN" --out plan --max-new 12
cat plan/development.json
"$S" research --config "$PLAN" --trace "$QWEN" --out plan --resume
"$S" report --run plan --out plan.html
~~~

也可以一次调用 SDK，在新的输出目录完整执行。

~~~python
from pathlib import Path
import os
import servefold as sf

p = Path(sf.__file__).resolve().parents[1]
r = sf.research(p/"examples/research22/qwen.json",
                trace=os.environ["QWEN"],out="planning")
print(r["result"]["development"])
print(r["result"]["all_windows_cost"])
sf.report("planning","planning.html")
~~~

## 读结果

按 qwen.json 的选定位置起，每窗 4096 人，一次 2、3、4 个副本各跑 least、kv 和两个 Python 策略。前 12 格为开发窗。每窗独立，使用相同单卡价格，先比较满足门槛的精确总卡时，完全相同时按 p90 E2E 和配置顺序。latency 把 p90 E2E 放在第一优先级。separate 把联合要求换为两列分别通过，其他顺序同 cost。保存平局名单。无符合者，selected 为 null。

- development.json 保存开发期输入和三种选择。迁移期每个窗口按原选择检查同一请求的联合服务要求。pass 为真实执行的模拟器结果满足联合门槛，unsafe 为选中却失败，miss 为拒绝但有可行解，both_infeasible 为拒绝且无解。额外成本只在 pass 时相对该窗合格最低卡时计算。
- w0 到 w3 中的 input/ids.csv 把窗口 ID 对回原请求和行号。每窗 m4/control/alternate-diff 下的 impact.csv 和 comparison.json 说明改派影响、两侧门槛变化、资源事件及首次决策变化。same 为固定原动作的控制。强制动作不具备部署候选资格。若没有可改派的可见命中，会记录 not_triggered。
- cross/cells.csv 逐窗核对通过人数，cross/candidates.csv 汇总最坏窗。cross/windows.json 为独立的事后窗口分析，使用其自己的副本数优先规则。index22.json 的 all_windows_cost 和 all_windows_latency 分别按所有窗的卡时之和与最坏 p90 排序，均要求每一窗满足联合限制。它们使用了迁移窗信息。
- 本例使用 position 费用模型。所有赢家和损失都针对该服务假设。真实设备上的选择需另查[配对结果](holdout22.md)。

## 自有数据

将配置与相对引用的策略一起复制，或改用策略的绝对路径。format 可改为 csv，输入格式按 ingest 接口。windows 使用从 0 起的 start 和正整数 limit，按行号递增且互不重叠。common.pool 不填写 instances，副本数由 replicas 指定。slo 的 required_percent 是 1 到 100 之间的整数。intervention 可省略。完成后换输入、策略或服务合同都应使用新目录。恢复会重新校验已完成的格子。
