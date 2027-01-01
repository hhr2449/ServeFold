# 从公开会话到 live24

安装在 SF 时，先运行四个合成请求。该例用固定纳秒价格和一条共享链路，含不同延迟的双亲汇合。所有输出必须使用新路径。

```bash
P="$SF/libexec/servefold"
base="$P/examples/workload24/small.json"
"$SF/bin/servefold" live24 --config "$base" --out tiny
```

## 从自备原件取完整窗口

转换用装有 PyArrow 25 的 Python 3.11+。WEKA 需要包内 experiments/external/weka.py，不能用 -O。转换只读本地文件，运行只读生成的 config.json，无需 PyArrow。复制 base 的部署、价格、路由和时限，替换 source 与 requests。先去除与原身份绑定的 override 和 compare。

```bash
tool="$P/python/workload24.py"
python3 -IB "$tool" weka "$WEKA" tree --base "$base" --start 7 --count 1 --speed 20 \
  --expected 74b2679bf6a2786df097fa059c06f9d6b47cf8b4073680427e7a4a0d2d0121d6
python3 -IB "$tool" polaris "$STEP" rolls --base "$base" --start 0 --count 4 --lanes 2 \
  --expected 11102e7f5ac1b03e2c77839aca8fd7e1aab78db554e5f4ecfae017228338a999
"$SF/bin/servefold" live24 --config tree/config.json --out replay
```

* [WEKA](https://huggingface.co/datasets/semianalysisai/cc-traces-weka-062126) 示例为转换修订 77c0b06982a8982da9effa736bc3c9cad3166819 的 default/train/0000.parquet。按物理行取连续完整会话，零基。每棵会话起点归零。检查 64 位置块和每调用正长度、总长 ≤262144。输入是块数乘 64，有高估风险。输出按记录。模型名称隔离页身份，全部模型映射到同一合成价格池。
* [POLARIS](https://huggingface.co/datasets/ftajwar/maxrl_qwen3_4B_base_polaris_rollouts) 示例为修订 61b6b417d65fc3a853548fa2caf17a4a8566a2ad 的 data/step-0001.parquet。按物理组号从零取完整组，连续 16 行须同 uid、同 step 和同提示。所取每个 uid 在全文件恰有 16 行，提示及输出词元都在 Qwen3 的 0 至 151935 范围。按真实词元数组计数，包括已记录的 EOS，保留截断样本。窗口内从 lane 0 轮转，新的组在本 lane 上一组全部实际完成后释放。分组来自原件，lane、并发宽度和屏障为实验设定。

两项数据卡均标明 Apache-2.0。上述 --expected 可选，指定后比对全文件。--private 取消所有共享页标签。默认 WEKA 以会话、模型、启发式流范围和完整祖先分配页，POLARIS 按同一窗口的提示词元前缀，仅完整 16 位置页可共享。不会将文本、词元序列或原始块号写入配置。

## 读懂依赖

ids.csv 对照逻辑身份和物理行。WEKA 的 outer 和 inner 是源位置，inner=-1 表示外层调用，agent 来自内层所属组。edges.csv 记录离线推导的直接依赖、等待起点和父结束到子开始的有符号间隔。原件能核对嵌套与时钟，不能确认请求之间的因果关系。manifest.json 登记输入、转换器、配置和映射散列。仅 config.json 送给执行器，输出长度供引擎使用，在线派发遵循 live24 的可见状态。

默认 --clock inferred 复用包内分流、派生和汇合规则。若推定父尚未结束，子改依赖父的释放条件并保留开始时差。显式 dispatch 同样处理。--clock agentx 保留原图的判断，即使前导调用与下一请求重叠，也可能施加完工屏障。--clock recorded 在非重叠完成边还保留记录的结束至开始间隔，用于敏感性分析。所有模式均在图构建后按实际完成重算释放。等待来自图假设，工具服务与硬件价格不在原件中。

release 边将父的绝对下界及各祖先完工约束都加上偏移。同一父的多项下界取最大。先累加毫秒再按 --speed 换成整数纳秒，向下取整。edges.csv 的 lag_ns 只表示直接边，不宜把逐边取整后的数再相加。config.json 的 floor_ns 和 parents 是展开后的执行条件。多个父和绝对下界同时成立时取最迟者。时序相同按拓扑配置行序，源序号打破平局。切窗不补人，遇超域会话请显式重新选择窗口。

## 直接比较部署，再离线重算门槛

```bash
pick="$P/python/choice24.py"
python3 -IB "$pick" capture "$base" receipts.json --cli "$SF/bin/servefold" --only
python3 -IB "$pick" analyze receipts.json --out decision.json
```

capture 只支持有正时限的 split、least 基准和单次模型工作，无工具、重试或撤销。--only 只用给定部署，省略时取基准前 1 或 2 台 P 与前 1 或 2 台 D 的所有非空组合。2P2D 基准共运行 16 格，--only 为 6 格。默认对配置首行的第 0 次尝试强制去 P1，--target 可指定逻辑名。若策略本就选 P1，该动作无效果。P 只有一台时只跑 least。2P 还比较 prefix 与 least 上的单次改派。prefix 代表已派发提示的亲和线索。每项只通过所指定的 CLI 执行。首次输入的逐帧审计可能较慢，若将 audit 设为 false，所有臂都跳过每帧全页归属复核。

每个部署先取自然 least 的首次实际到达，用作同一部署的冻结时刻，去掉父边。所有策略的 live 与 frozen 都经过原生引擎，冻结 least 须复原基准逐人的终态、派发、页和时刻。每次运行的明细在临时目录写出，保留紧凑回执、各表散列、原始约束及逐人的 P/D、派发、就绪、解锁、首词、完工等时刻，单位 ns。capture 的回执输入无需再访问原件。要查全部事件，可用原配置和对应 arm 的部署、策略、override 重新调用 live24，在 frozen 情形更改 parents 和 floor_ns。

analyze 支持按时间顺序传入多份不同窗口回执，要求版本、部署、动作规则与时限一致。每窗按所有人同人双达标、向上取整的 --percent（默认 95）判合格，未全员成功则不选。合格者依次比较 P+D、从零至排空的副本纳秒、最近秩完工 p95、输入序。null 表示无解。previous_choice 是上一窗口独立选出的候选，previous_result 在这一窗复核。--slo TTFT_NS E2E_NS 离线重算两条正时限。frontier 表示两门槛同比例缩放时，各行从 from_ttft_ns 起至下一行之前的赢家，不能据此声称事先预测。

对每个候选，先看 vs_least，再看 frozen_vs_live。gained 和 lost 以比较的前者为新臂，后者为参照。release 用冻结臂自身的父终态代入原图，与 floor_ns 取最大，逐个有父请求计 early、exact、late。changes 的 delta_ns 为实到减下界，binding 给决定性父项，null 为绝对下界。含早发一律记 early。无早发且有晚发为 late_only。late_only_prediction 只把这类候选换成冻结分数再选，late_corrected 仅把这类候选恢复为闭环分数再选。它们是离线定位误差的对照。

## 固定总资源

例如最多四个资源的所有非空 P/D 分配要求基准配置 p、d 各含三行。用重复的 --size 选取每个池的前若干行。候选顺序用于最终打破平局。指定一项 --size 也能只核一个部署。只要 P 多于一台就另加 prefix 和首人强制去 P1，两种干预仍共用该部署的 least 参考。

```bash
python3 -IB "$pick" capture pool.json wider.json --cli "$SF/bin/servefold" \
  --size 1 1 --size 1 2 --size 2 1 --size 2 2 --size 1 3 --size 3 1
```

每个池分别最多两台和两池合计最多四台会给出不同的可行集合。报告最少资源时请同时给出所选集合。


## 跨窗口选型

下面的两个合成窗口只需标准库和已安装的 servefold。第一步先决定下一窗口用哪个部署，第二步再看到那一窗口的执行记录。无需公开原件或 PyArrow。小例按每批启动加位置数计费，下一窗有四个 6400 位置请求同时进入。其后一个请求等待四者全部结束。

```bash
P="$SF/libexec/servefold"
pick="$P/python/choice24.py"
demo="$P/examples/workload24"
python3 -IB "$pick" capture "$demo/small.json" first.json --cli "$SF/bin/servefold" --size 1 1 --size 1 2
python3 -IB "$pick" analyze first.json --save-lock chosen.json --out historical.json
python3 -IB "$pick" capture "$demo/next.json" second.json --cli "$SF/bin/servefold" --size 1 1 --size 1 2
python3 -IB "$pick" analyze second.json --use-lock chosen.json --out transfer.json
```

--save-lock 可同时给 analyze 多份历史回执。仅保留在每个窗口都满足联合门槛的候选，依次选最少资源、最小总副本纳秒、最小的各窗最坏完工 p95、输入顺序。无共同方案时 choice 为 null。--use-lock 要求相同程序、资源、动作规则、时限及比例，拒绝与历史完全相同的配置。若对同一数据源切窗，还应按 ids.csv 检查行及组交集。不同配置摘要不能证明样本独立。

transfer.json 的 locked_choice 是原决定，live 为看到新窗口后的最佳候选。locked_result 的 best 表示正确，excess 为可行但多配，same_size 为同档较差，infeasible 为原决定在新窗失败，abstained 为新窗有解但历史弃选，no_solution 为两者均无解。若新窗口也无解，已选择的方案仍计 infeasible。分开核对 live 是否为空，以区分可避免的误选。

## 从一份旧到达表推算别的部署

默认每个部署基于自己的 least 真实闭环取得到达，先后顺序不会影响候选次序。使用 --freeze-from 2 2 时先运行所列的 2P2D least，保存实际到达，再给其他所有候选套用这一张表。参考部署必须在网格内，平局仍按声明顺序。所有部署都要跑真实闭环，以便核对旧表预测是否失败。此选项用于分析误差，不能直接换算加速比。

```bash
python3 -IB "$pick" capture pool.json common.json --cli "$SF/bin/servefold" \
  --size 1 1 --size 1 2 --size 2 1 --size 2 2 --size 1 3 --size 3 1 --freeze-from 2 2
python3 -IB "$pick" analyze common.json --out common-decision.json
```

frozen_result 评价使用旧表选中的方案在真实闭环中是否可行。即便没有 early，仍要逐个看 late 的 delta_ns。与实际可用相比晚到的子请求可能暂时让其他请求少等，导致它们看似达标。late_only_prediction 给出只采用此类旧表分数的选择。启用了实体 P 缓存的版本还记录 prefill_tokens、prefill_reused_pages 和 prefill_evicted_pages。hit_pages 只计 D 命中。

## 单请求计算下界

```bash
python3 -IB "$pick" bound tree/config.json --out bound.json --percent 95
```

仅需标准库，不执行引擎。适用于 split 固定价、P 产生首词、未开启同批前缀合并。将每次 P 启动费乘以处理该提示必需的最少轮数，加上每位置费用，取各 P 的最小值。每轮单请求最多处理预算与单请求上限中的较小者。开启 prefill_cache 时乐观地假设所有可复用的完整前缀都在 P，至少保留最后一个位置。没有利用未来输出，也不根据下界路由。

unavoidable 列出该乐观下界仍超过两条时限较小者的请求，max_passed 是最多能通过的人数。若 status=excluded，增加相同价格的 P 或 D 也不能让当前提示长度和缓存设置满足要求。open 只说明下界尚未排除，仍要实际回放以判断并发、传输与完成时限。

## 将已报告的 P 驻留纳入选择

在支持 resident 的正式版本上，给基准配置加 prefill_cache=true，保留 route=least。--resident 给多 P 候选各加一个按可见驻留报告选择的策略，默认不增加。与 prefix 区分，后者只记已派发请求的提示路径。下面是使用随包合成小例的操作。

```bash
python3 -IB - "$base" <<'PY'
import json,sys
from pathlib import Path
config=json.loads(Path(sys.argv[1]).read_bytes())
config["prefill_cache"]=True
with open("enabled.json","x") as f:
    json.dump(config,f)
PY
python3 -IB "$pick" capture enabled.json cache.json --cli "$SF/bin/servefold" --only --resident
python3 -IB "$pick" analyze cache.json --out cache-decision.json
```

在回执的 arms[].people 中，resident_pages 为派发时目标 P 的可见量，-1 表示该项未用。p_hit_pages 为准入时实际复用量。报告与准入时刻不同，报告发送与驱逐可能尚未可见。affinity_pages 来自派发历史，pd_pages 是 D 实际需要的传输页。若版本启用了同批合算，batch_pages 单列，不能再作为 P 已驻留页计一次。

## 按需保存逐人记录

支持 observability=requests 的安装版可在基准配置中指定该值。choice24 和 [容量应用](capacity24.md) 读取 attempts.csv 及逻辑、派发结果，按物理派发号和原逻辑行交叉核对。P 实算取 p_tokens，跨批实页取 reused_pages，D 复用取 hit_pages。尚未预留 D 的行在原表为 -1，计入合计的 D 复用为零。保留 audit 的显式选择。

WEKA 支持新引擎的 key_pages=4。给转换基准显式设置后，用一个标签表示原始 64 个位置的四个页。默认仍逐页写入。POLARIS 每页独立比较，基准需保持 key_pages=1 或省略。离线 bound 仅接受固定 P 价格，拒绝 pricing 或 p_prices_ns。

## 合并多棵长提示树

可按零起始、严格递增的物理行号挑选多个完整 WEKA 会话。--rows 和 --count 互斥，不与非零 --start 合用。各树自己的第一项起点移到零，跨树没有依赖和前缀共享。manifest.json 的 rows 是实际物理行，count 是所选行数。下例须自备上面的首片。模板 pressure.json 用每台 P 12288 页、每台 D 32768 页、P 首词、P 缓存打开、每键四页和 requests 观测。费用为固定纳秒，合并起点、压缩等待和部署都是实验设定。

```bash
P="$SF/libexec/servefold"
python3 -IB "$P/python/workload24.py" weka "$WEKA" forest --rows 26 48 52 56 \
  --base "$P/examples/workload24/pressure.json" --speed 20 \
  --expected 74b2679bf6a2786df097fa059c06f9d6b47cf8b4073680427e7a4a0d2d0121d6
```

下一步按[容量规划示例](capacity24.md)对 forest/config.json 调用 resolve.py。
