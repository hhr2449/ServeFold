# 双副本路由、单卡和 TP2 校准

本目录配套的采集与估价代码（源码目录 experiments/device20）面向 Linux，标准库分析可离线运行。采集使用已装的 vLLM 0.31.0、PyTorch 2.13.0、pynvml、本地 Qwen3-8B BF16 和满足要求的空闲 NVIDIA 设备。涉及内部调度器接口，只针对上述配置验证。实验数据为合成 token，提示前 128 token 按键共享，其余请求按 ID 唯一。每个案例清空前缀。单卡和 TP2 分别校准。

离线安装包只附 import20、estimate20、cases20、links_eval20。以下采集、诊断及回放命令须切换至解包后的完整源码目录，并另备所列设备环境。

## 环境和单卡

只在有使用权的设备上执行采集。事先确认两卡拓扑、空闲显存、CPU 及共享内存。两个环境可通过下列命令得到各自设备的化名。采集进程自行按化名查回完整 UUID，检查现有计算进程并核对 CUDA 映射。禁止用 Python -O 跳过断言。

```sh
make bin/servefold-H bin/servefold-cluster
H=$PWD/bin/servefold-H
C=$PWD/bin/servefold-cluster
cd experiments/device20
python3 -B -c 'import subprocess,worker20 as w; print([w.label(u) for u in subprocess.check_output(["nvidia-smi","--query-gpu=uuid","--format=csv,noheader"],text=True).split()])'
export SF20_MODEL=/path/to/Qwen3-8B
export OMP_NUM_THREADS=4 VLLM_USE_V2_MODEL_RUNNER=0 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 VLLM_NO_USAGE_STATS=1 DO_NOT_TRACK=1
```

将 A、B 分别设为同机的两个不同化名，另一个主机使用 X。每次命令用新目录，先封存后测量。若分析与设备分开执行，只需将生成的压缩包送回分析端，分析端连续使用同一份二进制。下例是 Bash 入口。

```sh
collect_device20() {
  local id=$1 rc=0
  shift
  mkdir "$id" || return 1
  date -u +%FT%TZ > "$id/start.utc"
  timeout -k 40s 720s python3 -B -u "$@" "$id" > "$id/run.log" 2>&1 || rc=$?
  date -u +%FT%TZ > "$id/end.utc"
  echo "$rc" > "$id/status"
  [ "$rc" = 0 ] || return "$rc"
  tar -czf "$id.tar.gz" "$id"/*.json "$id"/*.utc "$id/status"
}
collect_device20 fit worker20.py "$A" train
python3 -B estimate20.py seal "$H" fit.tar.gz sealed
collect_device20 sample worker20.py "$A" test
python3 -B import20.py sample.tar.gz imported
python3 -B estimate20.py compare "$H" sample.tar.gz sealed scores
python3 -B diagnose20.py scores/comparison.json scores/boundaries.json
```

使用 16 token/页、12 并发、384 token 预算、同步 eager、整段输入准入、APC。289 物理块含空块，288 可用，144 与 145 通过预留块实现。表按纯预填充 token 和纯解码批宽的中位整步时间拟合，区间内插值，范围外取端点。混合批用总 token 基价加非负解码修正。未拟合上下文长度项。step.bin 用于独立预测，unit.bin 只按实际入轮复核控制轨迹。不同设备、TP 度、调度域、计价范围不可混用。seal.json 记录输入生成器、二进制和各文件摘要。compare 需要同一二进制，重新构建后用原训练包重新 seal，并将重算和原封存的结果分开。

## 双副本、异机与双卡单实例

```sh
python3 -B dual_eval20.py seal "$C" sealed/step.bin routing
collect_device20 pair dual20.py "$A" "$B"
python3 -B import20.py pair.tar.gz messages
python3 -B dual_eval20.py compare "$C" sealed/step.bin routing pair.tar.gz routed
# 在另一台设备执行采集，取回 cross.tar.gz 后用原表分析
collect_device20 cross worker20.py "$X" independent
python3 -B estimate20.py compare "$H" cross.tar.gz sealed cross_scores
# 在双卡主机且双副本退出后执行
collect_device20 tpfit tp20.py "$A" "$B" tp2
python3 -B estimate20.py seal "$H" tpfit.tar.gz tp_sealed
collect_device20 tptest tp20.py "$A" "$B" tp2test
python3 -B estimate20.py compare "$H" tptest.tar.gz tp_sealed tp_scores
python3 -B account20.py billing.json fit.tar.gz sample.tar.gz pair.tar.gz cross.tar.gz tpfit.tar.gz tptest.tar.gz
```

双副本各一个 TP1 进程和页池。父进程只使用已收到的副本完成与前缀消息。dispatch.csv 是主机单调钟绝对 ns。no_cache 固定历史和当前负载消去缓存，no_feedback 保留此前已落地分派并消去全部反馈，均为本次动作对照。requests.csv 为从案例零点起的相对 ns，cached 按各次调入累计 token，可含抢占后的自复用。p90 为最近秩，吞吐按计划零点至最后输出和生成 token 计。report.json 的 free 沿预测时钟自行选址，fixed 固定实测接收者。单实例 TP2 使用多进程执行器和一套调度器，host_forward 区间记录主机调用；表按共用整步时长计一次。上述测量都不提供 GPU 内核占用率。

## G5 同机预填充和解码交接

前一实验退出、两卡均空闲后，在相同环境执行。采集过程需要两个独占 GPU、约 1 GiB 可用临时盘和 vLLM 的 ExampleConnector，兼容的 Qwen3-8B 配置具有 36 层注意力。

```sh
collect_device20 link link20.py "$A" "$B"
python3 -B links_eval20.py link.tar.gz link-report.json
```

两个独立进程固定分任 P 和 D，父进程事先配好仅绑定 127.0.0.1 的成对 TCP 连接，随后关闭监听。层文件只在各自临时目录使用，数据经套接字传递。D 端校验载荷后整体发布，注入并同步，再比对 P 与 D 首词及两臂四个输出。solo 分开发送，pair 让两条流同时争用本机回环。报告包含 sendall 用时、流重叠、收包后排队、校验、文件落地、实际注入、解码。两臂复用同一份预填充结果。此采集只固定 P→D 路由，D 逐个注入，不能据此推出跨机带宽或本地 KV 换出成本。

## 第二模型与 KV 载荷预算

同一张空闲卡、同一组工具。把 SF20_MODEL 改为本地 Qwen3-0.6B 目录。此入口只为无滑动窗口的稠密 Qwen3、BF16、TP1 计算 KV 载荷。配置文件摘要和服务参数均进入校准契约。引擎首次启动和模型加载时间计入采集成本。不得把一个模型的 step.bin 代入另一模型。

```sh
collect_device20 smallfit worker20.py "$A" train
python3 -B estimate20.py budget "$H" smallfit.tar.gz small_sealed
collect_device20 smalltest worker20.py "$A" budget
python3 -B estimate20.py compare "$H" smalltest.tar.gz small_sealed small_scores
python3 -B diagnose20.py small_scores/comparison.json small_scores/boundaries.json
```

页载荷是 K/V 两份 × 层数 × KV 头数 × 头宽 × 2 字节 × 16。预算为 342097920 字节，容量取整后再减 1 个保留块。8B 为 144 可用页，0.6B 为 185 页。测量通过锁页保留这部分可用额度，仍分配 289 物理块。budget 另含 144、145、288 页三档。从原始记录的实际入轮重放和按计划到达的首个分歧分别见 control.first_diff 与 first_planned_diff，后者 at 从零开始。

## 双副本按实际提交轮的独立控制核对

```sh
python3 -B dual_replay20.py "$H" sealed routing pair.tar.gz dual_controls
```

在 import20.py 和 dual_eval20.py 之后执行。先按实际派单把全局 ID 投影到各副本的局部序号，按每条请求在本地提交前已完成的整步数作为输入时钟，用单步单位费用重新决策。逐步比较两次空槽、抢占和有序授予，将首轮、首词轮和末词轮定位到设备实测时间。report.json 的 local_to_global 保留局部 ID 到全局 ID 映射。随后比较原始预测与实测路由第一次不同之处。首差之前两条历史选择相同，delta 列出此前完成消息已到一侧、尚未到另一侧的请求。首差之后的路径已受历史落点影响，不继续单点归因。
