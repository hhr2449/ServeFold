# ServeFold 0.7.0 回放模块

以下命令从 modules/replay 目录执行。统一安装版使用 `servefold audit` 前缀，参见[用户入口](../../README.md)与[跨版本使用说明](PORTABILITY.md)。原有环境变量和 Python 包名 sf29 保留。

在 CPU 上回放同一份推理脚本，检查独立 C++ 引擎与 vLLM 原生控制的差异。模拟使用已给定的输出词，设备费用来自输入的虚拟时钟。适用于研究调度、缓存、请求到达与配置选择。没有模型前向或 GPU 性能预测。

Fast 的 `--fast-target` 可选 a772dcc2（默认）、e14cdc39、0.30.0 或 0.31.0。原生路径需另选匹配的版本。用 `./servefold intervals job.json --reference baseline.json --values 2 4 8 --out ranges.json` 可离线分析 a772dcc2 同一冷启动输入在不同预填间距下的首差。baseline.json 必须是间距 1 的完整 native 审计。遇到 unknown 需要按目标间距重跑，详见[条件与输出](PORTABILITY.md#local-prefill-intervals)。

## 一分钟看 Fast 的结果

在 Linux x86-64 解包根目录使用 Python 3.12。下列入口均在本地运行。每条写文件的命令都要给一个新路径。

```bash
bash sf29/fast/build.sh
./servefold doctor
./servefold run examples/demo.json --backend fast --audit --out result.json
./servefold explain result.json --out result.html
```

用浏览器打开 result.html。输入中的 alpha 和 beta 有 32 个相同的前缀词。缓存只有 5 页，两人无法同时完成，beta 被抢占后重新准入。在 JSON 的 rows 中检查 admission_hits 和 computed_tokens。详见 [示例](examples/README.md) 和 [C++ 使用说明](sf29/fast/README.md)。

## 原生与跨引擎核对

先按 [环境说明](ENVIRONMENT.md) 选择本地解释器和源码路径。`servefold` 启动脚本会设置 CPU 环境、禁用网络模型下载并固定单线程库配置。脚本本身不会安装依赖。

```bash
./servefold compare examples/demo.json --backends native hybrid fast release --out checked.json
./servefold explain checked.json --out checked.html
./servefold scan examples/scan.json --receipts --out decision.json
./servefold explain decision.json --out decision.html
```

|模式|实际执行|
|---|---|
|native|固定 vLLM 模拟 PR 的 LLMEngine、EngineCore、Scheduler、KVCacheManager 和模拟工作器，逐轮|
|page|同一原生对象，稳定解码跨页推进，空间不足时退回页内，普通等待队首可用深度判断|
|depth|在 page 基础上，对抢占后等待的请求判断可复用前缀深度|
|carry|在 page 基础上，沿用有确切有效期的原生拒绝|
|hybrid|先查深度，仍不确定才尝试使用上轮拒绝|
|fast|独立 C++ 引擎，逐案启动，不需要 vLLM|
|release|隔离的 CPU 发行轮包，执行其原生控制，配外部给词与计时适配器，见[说明](sf29/release/README.md)|
|release-step|同一发行轮包，稳定解码段合并调度，仍然每轮调用前端|
|release-depth|同一发行轮包，合并调度并按段交付前端，记录原来的虚拟逐词时刻|

**使用建议**　先用 Fast 扫描。需要核对时优先运行 native 与 fast。再加入 hybrid 验证加速，加入 release 分清两个 vLLM 路径是否也不同。compare 默认审计，首个名字是比较锚点。三种基础路径均可用时 triage 还列出三组两两差异，不能按多数投票归因。新作业清空请求和缓存。

compare、corpus、diff 返回 0 表示所选合同内的各项核对相等，1 表示存在 different、partial 或 incomparable，2 表示执行错误。先读 checks、coverage、missing、problems 和 first。实际执行后端见 backend，回退见 fallback。即使回退结果逐词相同，未执行的加速也标为缺测。scan 结果单独读 status。optimal 限于所有候选经过原生验证的指定网格。只核赢家通过时最多声明 feasible，未核对时仅有 nomination。`--receipts` 将每次实际执行的输入和完整结果保存在输出旁的 .runs 目录。

## 自己的数据与常驻执行

- 参考 [turns.json](examples/turns.json)。时间为整数纳秒，允许范围为 0 至 2²¹ 秒之前。ID 为去重的整数或字符串。提示、输出均为非空词序列，词号 0 至 8191。两者总长不超过 min(65536, 页长乘可用页数)。可用页数不含保留空页。步预算至少为 2 且不小于槽数。父子边的延迟为 lag_ns，子请求的 arrival_ns 填 0。多父取父完成加各自延迟的最大值，同刻按输入顺序。
- 同步 FCFS 或 priority，单模型描述、单组完整注意力。四种加速要求 P32 或 P64、APC 与 full_isl 打开、无水位与外部传输等，另检查实际引擎属性。未满足条件但逐轮可执行时明示回退。各端参数范围见分项说明。大页池按容量占用宿主内存。
- 固定步价用 `{"kind":"step","step_ns":5000000}`。线性价用 `{"kind":"linear","base_ns":2000000,"prefill_token_ns":9850,"decode_token_ns":6000,"decode_kv_ns":2}`。计费与虚拟到达决定调度分支，真实测得的程序耗时另记。
- `./servefold qwen trace.part --start 100 --count 32 --out job.json` 将已有的本地 JSON Lines 连续片段转换为脚本。起点从 0 数，四字段为 timestamp 秒、input_length、output_length、hash_ids。按每 16 词完整前缀键构造替身，尾部和输出补合成身份。可用 `--settings examples/demo.json` 指定另一份输入的时钟与容量，需能容纳该窗口。
- `batch` 仅运行一个后端，`corpus` 逐案核对多个后端，共用进程及可复用的原生会话。每行一份 JSON 输入，串行运行。大批量默认只留非相等案的完整输入和报告，`--keep-all` 保留全部。输出可能含输入词号。CLI 不向外传递请求。

```bash
python3 -c 'import json,sys; [print(json.dumps(json.load(open(p)))) for p in sys.argv[1:]]' examples/demo.json examples/turns.json > jobs.jsonl
./servefold corpus jobs.jsonl --keep-all --out checks.json
./servefold explain checks.json --out checks.html
./servefold batch jobs.jsonl --backend fast --audit --out fast.jsonl
```

- `run` 与 `batch` 默认轻量，增加 `--audit` 获得逐轮审计。`compare`、`corpus` 与 `diff` 用 `--light` 选择轻量。轻量按 ID 对齐实际释放、提交时刻、输出、逐词时刻、首词、完成和首次命中。审计还比较各次准入、计算、抢占、逐轮授予、受害者、领页和空闲量等可观察量。两端都有相应记录时才比较扩展字段。没有检验每张物理页编号或模型输出质量。
- 对两份独立 run 回执可离线使用 `./servefold diff left.json right.json --out diff.json`。已定位真实分歧后可用 `./servefold reduce checks.json.cases/1.input.json --baseline checks.json.cases/1.json --backends native fast --max-trials 12 --out witness.json`。示例路径假设第一行出现该分歧。保留签名的有界缩减不保证全局最小。相等或缺测时不会伪造反例。

Python 入口与命令行共用 Runner。直接使用时在启动解释器前完成与 `servefold` 相同的环境准备，保证包和目标 vLLM 路径可导入。原生钩子为进程级，每进程串行使用一个会话。

```python
from sf29 import Runner
import json
with open("examples/demo.json") as f:
    job = json.load(f)
with Runner() as runner:
    report = runner.compare(job, ["native", "hybrid", "fast"])
    print({k: v["status"] for k, v in report["checks"].items()})
```
