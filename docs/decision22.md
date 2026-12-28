# 从独立预测与实测记录核对容量决策

在同一任务的候选中先剔除超出总页预算或不达标的配置，再选总页数最少、p90 完成时延最低的一项。仍相同时按清单中候选的先后顺序。没有合格项就拒选。每个任务可比较不同副本布局、页数、路由等，只在同一页的容量可比时使用总页数作为成本。

## 调用

Python 3.10+，只用标准库。使用可导入 `decision22` 的 Python 执行下列命令。三个输入均为本地文件，最后一项是要新建的结果目录。已有目录会报错。

```sh
python -m decision22 manifest.json predicted.csv observed.csv result
```

```python
import decision22
summary = decision22.audit("manifest.json", "predicted.csv", "observed.csv", "result")
print(summary["pairs"], summary["results"])
```

## 准备输入

先确定任务、ID 全集、候选与门槛，独立生成预测表并在采样前保存清单及其摘要。预测与实测的 CSV 均按下列顺序写 UTF-8 表头。预测的 source 填 `predicted`，实测填 `observed`。

```csv
source,case,total_pages,workload_sha256,id,attempt,planned_ns,first_ns,finish_ns
```

* case 是全局唯一的候选名称，例如 `day1-2x144-least`。total_pages 是该配置各副本可用页之和。两列都须与清单一致。
* 每个任务使用相同的请求 ID 集合、计划到达及 workload_sha256。摘要由各自的输入记录独立计算，采用双方约定的一致字节表示。包含请求身份、输入内容或其指纹、计划到达、输出要求等固定项。不可从另一侧复制摘要来掩盖输入变化。程序只看到摘要及时间，无法从逐人时延还原提示内容。
* 每行是一条已完成请求，id 为非空字符串，本版只接受 attempt 为 0 的单次请求。时间均为同一运行内、同一起点的非负整数纳秒，按计划到达、首词、完成递增，可相等。时延从计划到达开始计，包括排队。预测与实测可乱序，按 case 和 id 配对。缺行、重复、超出清单的记录、不一致的工作负载、页数或计划到达都会终止核对。未完成的采集不能作为全拒结果。
* 清单 `schema` 固定为 `ServeFold.decision/1`。ttft_ns 和 e2e_ns 是首词和完成时限，budgets 是要分别核对的非负总页上限。tasks 中每个 task 名称唯一，ids 明列全集，cases 列出该任务全部候选。prediction_sha256 必填，按预测文件原始字节计算。已有独立封存的实测摘要时可再给 observed_sha256。摘要核验不提供封存时间证明，前瞻留出需另存产生时间和派发记录。

下面的合成示例生成可直接调用的三个文件。两个候选的总页分别为 288 和 576，较小候选的预测与实测完成时间分处临界值两侧。请在空目录运行。

```python
import csv, hashlib, json
from pathlib import Path

def sha(data):
    return hashlib.sha256(data).hexdigest()

header = "source,case,total_pages,workload_sha256,id,attempt,planned_ns,first_ns,finish_ns".split(",")
cases = [{"case": "small", "total_pages": 288}, {"case": "large", "total_pages": 576}]
workload = sha(b"task1,id0,planned=0,prompt=hello,outputs=8")
def write(name, ends):
    with open(name + ".csv", "x", newline="", encoding="utf-8") as stream:
        table = csv.writer(stream)
        table.writerow(header)
        for c, finish in zip(cases, ends, strict=True):
            table.writerow([name, c["case"], c["total_pages"], workload, "id0", 0, 0, 100, finish])

write("predicted", [1450, 1050])
plan = dict(schema="ServeFold.decision/1", ttft_ns=900, e2e_ns=1400, budgets=[288, 576],
            prediction_sha256=sha(Path("predicted.csv").read_bytes()),
            tasks=[dict(task="task1", ids=["id0"], workload_sha256=workload, cases=cases)])
with open("manifest.json", "x", encoding="utf-8") as f:
    json.dump(plan, f)
write("observed", [1350, 1100])
```

固定门槛下，288 页会误拒，576 页会多配 288 页。示例数字均为纳秒。

## 读结果

两项 p90 使用最近秩，即各自取升序第 ⌈0.9N⌉ 个值，均不超过时限才通过。`joint` 要求至少 ⌈0.9N⌉ 个相同请求同时满足两项时限。两种判定分别选型，时延比较均使用 p90 完成时延。比较对象是同一组候选中用设备实测作出的最优选择。

|文件|内容|
|---|---|
|paired.csv|每个 case、id 的两侧时延和逐人同时达标标志|
|cases.csv|每候选两侧的 p90、达标人数及达到门槛所需的最小倍率刻度|
|choices.csv|固定时限下按任务、预算、规则列出预测 pick 和实测 best，空值表示拒选|
|intervals.csv|两个时限同比例变化时的全部可行性边界和每段选型|
|summary.json|输入摘要、配对数、固定判定计数、按区间长度统计的各类别占比|

判定互斥。right 为两侧选中同一项，both_refuse 为两侧都无解，false_refusal 为仅预测无解。unsafe 表示被选者实测不达标，best 为空说明实测全拒，有值说明尚有可行替代。excess 表示被选者达标但更多页，extra_total_pages 为多配总页。route 表示页数相同且可行、选错候选，regret_ns 为因此增加的实测 p90 完成时延。空的损失列不参与相加。

两个时限同时乘以倍率 x，在 [0.5, 2) 内按整数刻度精确分段。令 U 为 summary.json 的 ticks_per_unit，即两个时限和 2 的最小公倍数。区间为 [start_ticks / U, stop_ticks / U)，固定门槛 x = 1。按任务等权、区间长度等权汇总，interval_percent 表示门槛敏感度。它不能估算实际设备故障概率或置信区间。
