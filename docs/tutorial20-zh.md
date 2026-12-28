# 用 ServeFold 研究一次在线改派

[执行路径与组合边界](modes20.md)列出了每种模式可用的策略、信息和计时方式。只跑本页的合成示例，无需模型权重或外部数据。

下面用 7 条合成请求做一组可复现实验。先按最少未完成数分派，再将一条请求交给另一台机器，并让调度器继续在线决策。我们要找出哪些请求从满足首词时限变成超时，以及原本已经开始执行的请求会受到什么影响。

## 1. 在新目录安装

在 Linux x86-64 或 WSL Ubuntu 中准备一个只放有 ServeFold.pyz 的新目录。先核对交付清单中的 SHA-256。需要 Python 3.10 及以上版本、venv、SQLite、兼容的 glibc 和 libstdc++。示例运行不需要下载模型、连接网络或安装第三方 Python 包。

~~~sh
python3 -I ServeFold.pyz ./sf
SF=./sf/bin/servefold
"$SF" --version
"$SF" demo --out first
cp -r sf/libexec/servefold/examples .
~~~

查看 `first/000000/requests.csv`。首次示例用 8 条请求、两台独立副本和内置 4090 费用表检查安装。后面的 7 条请求使用合成的位置时钟。配置文件内的相对路径以该文件所在目录为准，命令行覆盖项和 Python 字典内的相对路径从当前工作目录解释。每次运行选一个新目录，只有显式恢复可以复用已有目录。

## 2. 导入自己的负载

~~~sh
"$SF" ingest examples/ingest20/shared.csv --out imported
"$SF" online --trace imported/trace.csv --config examples/online20/pool.json --out my-run
~~~

对照导入目录的 `manifest.json`、`ids.csv`、`trace.csv` 核对原始 ID、到达时间、输出上限、共享页和来源摘要。完整页长为 16 个 token。前缀按整条父路径识别。缺少共享身份的数据只能做私有前缀分析。真实 Qwen B 窗口见[导入说明](ingest20.md)。

## 3. 改变一个决定

~~~sh
X=examples/online20
"$SF" measure online --config "$X/pool.json" --events --out base
"$SF" measure online --config "$X/pool.json" --events --override '{"id":2,"instance":0}' --out same
"$SF" measure online --config "$X/pool.json" --events --override '{"id":2,"instance":1}' --out other
"$SF" compare base same --ttft-ms 6.5 --out same-pair
"$SF" compare base other --ttft-ms 6.5 --out other-pair
"$SF" explore other-pair same-pair --port 0
~~~

打开终端输出的本机地址。先看新增超时和恢复达标的人数，再点击第一个落点变化。ID 从 0 开始。请求 2 的原提议与实际落点分开保存，后续请求 3 的提议也会改变。切换到原机对照，检查所有完成时间是否还相同。按 Ctrl+C 关闭浏览。运行开销来自 Linux 软件进程树。页面中的请求时间由模拟时钟给出。

- `decisions.csv` 记录派发次序、采样时间、提议、实际实例和该实例当时可见的完整页数。按 ID 和尝试号关联，不能靠行号连接。
- `requests.csv` 给出实际首词与结束时间。累计命中按 token 计，重入时可能再次命中。
- `impact.csv` 的正差值表示变慢。这里把两组结果统一按每人 6.5 ms 重新分类，包含等号。原配置自身的 6 ms 门槛只用于原始运行摘要。
- `comparison.json` 给出决策前缀核验、后续变化数、双方达标率所需计数和首差。相同派发前缀仍可能产生不同完成时间，因为已在执行的请求共享后来的批次。

## 4. 编写自己的策略

在当前目录保存 choose.py。对本轮未完成数最少的机器，优先选择可见共享页更多的一台，最后按实例编号决定。

~~~python
def choose(view):
    return min(view.workers, key=lambda w: (w.unfinished, -w.visible_prefix_pages, w.instance)).instance
~~~

~~~sh
"$SF" online --config "$X/pool.json" --events --policy choose.py --out custom
"$SF" compare base custom --ttft-ms 6.5 --out custom-pair
~~~

回调返回一个合法的 Python 整数。它只得到当前请求和可见快照。示例预留页面采用已知输出长度，路由视图不含该字段。需要调度器同样不知道输出长度时，将配置中的 admission 改为 grant。插件作为受信任的本地程序执行，请先检查源码。五个入口和原生编译命令见[扩展示例](extensions20.md)。

## 5. 搜索、恢复与复现

~~~sh
"$SF" search "$X/small.csv" --grid "$X/selection.json" --out full --requests
"$SF" pick full/surface.csv --ttft-ms 15 --finish-s 1
"$SF" ask "$X/small.csv" --grid "$X/selection.json" --ttft-ms 15 --finish-s 1 --out direct
"$SF" study --config "$X/study.json" --out study --max-new 1
"$SF" study --config "$X/study.json" --out study --resume
"$SF" export study --config "$X/study.json" --include-trace --out replay.zip
python3 -I -m zipfile -e replay.zip copied
"$SF" replay copied --out reproduced
~~~

单池网格先比较可行时的最少页数，再按原顺序解并列。完整搜索后的 pick 与直接 ask 应同时选择 8 页、批宽 4、预算 64。第二项研究比较四种在线路由，用符合约束的最小 p90 端到端时延排序。恢复前校验输入、引擎、策略、配置和已完成结果。留意两个研究的目标函数不同。

这里允许将随包的合成输入写入 ZIP。导出其他实验时默认不带输入，复现需要提供原始文件。导出包可能含可执行策略。只运行你信任并审查过的程序。继续阅读[窗口迁移](windows20.md)、[受限反例](counter20.md)、[固定分派与复制](replication20.md)及[设备证据](evidence20.md)。

## 复核公开工作负载的选型结论

在内部研究归档的根目录安装到 `./sf` 后运行下列命令。脚本只读归档自带的模拟统计表，使用 Python 标准库。无需获取原始输入或访问开发目录。单独拷贝安装器时需另外保留 `evidence/qwen-decisions.csv`。

~~~sh
./sf/bin/python -I sf/libexec/servefold/examples/online20/decision_rules.py evidence/qwen-decisions.csv choices.json
~~~

打开 `choices.json` 中的 `changed`。在已经研究过的 Qwen B 四个窗口、三个档位下，分项各 95% 与同请求联合 95% 共给出五个不同的单窗推荐，其中两项分项判定会把副本数减半且达不到联合目标。例如迁移 1 主档，双副本 capped 的两项人数分别为 3912 与 4049，但交集只有 3875，比所需 3892 人少 17 人。p90 用于可行项排序。切换到 `all_windows`，要求四窗都通过后，三档赢家均不变。

`fixed_four` 固定四副本。主档归零冷启推荐 least，连续流推荐 capped，两者在连续流的最坏窗 p90 E2E 相差 1.505826 毫秒。16 个策略窗的过线判断全部不变。连续流只测四副本，无法由此确定连续服务的最小副本数。

如需从输入重新模拟采样相位造成的排名变化，请按[真实窗口示例](study20.md#keep-the-reporting-clock-when-slicing-a-trace)另备完整 Qwen Bailian B 轨迹。公开输入需按原条款获取。默认只跑两个冷启动对照。

## 从实机留出检查推荐

在完整内部试用包中完成小型路由研究后，可直接打开下列报告。

~~~sh
./sf/bin/servefold explore study --device evidence/devices/G2.json --port 0
~~~

在 Model & resources 对照同一窗口、相同容量下的实测、自由预测和按真实落点回放。G2 的 144 页窗口出现了实际首选与自由预测首选不同的情况。另一组 288 页用了不同输入。若把 G2.json 换成 G1.json，可以在 private-7 的用户时限下比较两项 p90 分别过线和九成请求联合过线需要的最小页数。单个安装文件不含这些报告。设备实验的输入、时钟和测量范围见[实机指南](evidence20.md#inspect-the-internal-trial-reports)。
