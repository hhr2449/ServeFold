# 在一份任务里完成选型、干预与复查

在空目录用 Python 3 安装 Linux x86-64 离线包。只运行来自可信合作方的策略或自定义二进制文件，策略与本地程序的权限相同。外部依赖按题列出。

~~~sh
python3 -I /path/to/ServeFold.pyz sf
S=$PWD/sf/bin/servefold
P=$PWD/sf/libexec/servefold
"$S" research --config "$P/examples/research22/capacity.json" --out capacity --html capacity.html
~~~

第一题只需安装器。报告比较封存推荐和真实观测，联合门槛同时约束同一批请求。原始数对及复算见 [holdout](holdout22.md)。

## 一个公开输入、一份任务

QWEN 指向已取得的完整 Qwen B JSONL，来源、散列与顺序见 [窗口说明](transfer22.md)。从第 15120 和 73300 行各取 1024 条，行号从 0 开始。每窗独立空池。两种副本数，每种三条路由。只用首窗选型，下一窗检验锁定方案。政策选择时只见已送达的状态。三副本上对 KV 策略做实际干预，强制原选择为控制，强制另一副本后重新在线决策。

~~~sh
"$S" research --config "$P/examples/research22/budget.json" --trace "$QWEN" --out study --html study.html
"$S" recheck --run study --slo "$P/examples/research22/reevaluate.json" --out more.json
~~~

在报告中先看冻结方案能否通过后窗，再看所有窗口均满足的最小成本。后者使用了后窗观察。逐人联合比例的分母含全部请求。primary 方案沿用配置声明顺序打破最终平手，并保留 ties。复查先比实际 GPU 总费用，再比最坏窗口的 p90 完成延迟，仍并列就列出所有赢家。每个上限含等号。部分完成时不得选型。若要分段运行，首条加 --max-new 6，然后另一次加 --resume 并换新的 HTML 路径。研究进行中不要替换策略、输入、价格表或二进制。

在 reviews 增加场景可改变 ttft_ms、e2e_ms、required_percent、公共单卡时价 gpu_hour_cost 和单窗总费用上限 max_cost。价格用字符串分数时保留精确值。复查使用原有实派，不改提案、交互或回测已测价格以外的硬件。触发预算变化会影响实际路由时需重跑新配置。审阅的 lost 和 recovered 为各窗内部从 0 起算的请求 ID，外部行号见 w*/input/ids.csv。重复复查读取带索引的请求、事件和干预差异表，校验失败会停止。要验证独立来源请另存可信的 index22.json 摘要。

~~~python
from pathlib import Path
import os, servefold as sf
p = Path(sf.__file__).resolve().parents[1]
x = sf.research(p/"examples/research22/budget.json", trace=os.environ["QWEN"],
                out="sdk-study", html="sdk-study.html")
print(x["result"]["all_windows_cost"])
print(sf.rescore("sdk-study",[dict(name="custom",ttft_ms=200,e2e_ms=4000,required_percent=95)]))
~~~

CLI 和 SDK 两者任选一种执行。自定义 CSV 时把 format 改成 csv，调整不重叠的 windows，提供完整列，见 [导入](ingest20.md)。策略可用相对配置文件的 Python 路径。用自带 experiments/application22/credit.py 作为 choose 回调样例。静态池禁止同时指定生命周期、闭环任务图、两份输入或混合费用来源。换时钟、策略或到达必须另起研究。

## 千万级及其他单配置规模题

准备兼容 KVT1 或合法集群 CSV。KVT 路径代表已转换输入。示例沿用 32 个副本、计费表与含共享的固定策略。可复制 scale.json 并将 config 指向自备单配置文件。scale 不接受候选网格、PD、配置内嵌轨迹或部分执行。

~~~sh
"$S" research --config "$P/examples/research22/scale.json" --trace "$KVT" --out large --html large.html
"$S" recheck --run large --slo "$P/examples/research22/limits.json" --out thresholds.json
~~~

每人附加 20 字节归档，千万条共 200000000 字节。只要一次模拟，后续可任意改变所支持的时限、最低联合比例、分位或吞吐要求。数据格式见 [精确统计](metrics22.md)。未保存逐人路由与分配历史的摘要无法重建干预。超出标定表长度域时，结论只针对给定模型。若只需固定的摘要，可用 simulate --summary-only --analysis bounded 减少常驻内存。

## 设备选择

第二行可用随包的合成请求进行容量预测。第一行和第三行需要把 DATA 指向自备的同版本形状费用表及与输入匹配的设备标签。缺少实测标签时只运行第二行。

~~~sh
"$S" sku "$DATA/h200.json" "$DATA/b200.json" --shape 1 256 1024 0 0 --limit-ns 20000000
"$S" deploy select "$P/examples/f22/profiles.json" "$P/examples/f22/synthetic-private.json" --out forecast.json
"$S" deploy judge forecast.json "$DATA/labels.json"
~~~

sku 对同型号模型和版本的前向形状按声明顺序选择满足限时的首个设备。混合批、不同采集栈或默认域外查询会拒绝。deploy 先盲选容量再看实测，仅按时限选中不能保证输出逐词相同。action 需要给定本机时钟和调度前可见视图，tensor 需要 TP2 训练观测或已备模型，不随包分发原始采集。
