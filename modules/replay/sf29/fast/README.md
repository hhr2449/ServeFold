# Fast · 由 C++ 独立执行的脚本回放

在安装根目录执行。Linux x86-64 发行件包含 fast29 和 fast29-p64 时只需兼容的 libstdc++、glibc 和 Python 3.12 标准库。若解包没有保留可执行权限，先执行 `chmod +x sf29/fast/fast29 sf29/fast/fast29-p64`。若需要从源码编译，使用 Bash、GNU coreutils 和支持 C++20 的 g++。

```bash
bash sf29/fast/build.sh
./servefold run examples/demo.json --backend fast --audit --out fast-demo.json
```

自带二进制可省去第一行。若安装目录只读，可给 build.sh 传入可写输出目录，再把环境变量 SF29_FAST 设为该目录中 fast29 的完整路径。P64 从同目录取 fast29-p64。info(32) 与 info(64) 分别列出两份二进制的摘要。源文件必须随包保留。构建时以 C 排序规则依次列出 src 下的 *.cpp 与 *.hpp 并计算 SHA256 清单摘要，执行时与安装目录核对。回执同时记录二进制摘要。不同工具链可能生成不同的二进制。

```python
import json
from pathlib import Path
from sf29.fast import info, run

print(info())
case = json.loads(Path("examples/turns.json").read_bytes())
result = run(case, audit=True)
print(result["rows"][0]["admission_hits"], result["counters"])
```

## 选择单实例的调度行为

Fast 的 `target` 仅选择要模拟的调度规则，不加载对应的 vLLM。默认 `a772dcc2`，也支持 `e14cdc39`、`0.31.0` 和 `0.30.0`。一对 P32/P64 程序可处理全部目标。公共入口用 `sf29.run(case, backend="fast", audit=True, fast_target="0.30.0")`，CLI 用 `--fast-target 0.30.0`。直接调用示例如下。

```python
from sf29.fast import run

job = {**case, "config": {**case["config"], "prefill_schedule_interval": 4}}
result = run(job, audit=True, target="a772dcc2")
print(result["fast_runtime"]["target"], result["local_prefill_interval"])
print(result["cadence"], result["counters"]["held_chunks"])
```

config.prefill_schedule_interval 默认为 1，Fast 接受正整数至 2^63−1。各目标的 effective_config 都保留设定值。在单实例、无外部节流的范围，`a772dcc2` 的 local_prefill_interval 等于设定值，其余目标始终为 1。选择 `0.30.0` 时还要考虑单请求分块差异。

当下一执行轮距离上次预填不足设定间隔、存在可解码请求且没有容量阻塞例外时，暂缓预填。跳过运行中的未完成分块，继续处理后面的解码。等待队首先查缓存，只剩一词可以进入且不会重启间隔，剩余更多则本轮停止准入。运行中分块获得预订就触发预填标记，随后同轮撤授也保留。无暂缓且无抢占的轮末，仍在排队的请求会使下一轮解除暂缓。

审计下 cadence 记录冷起点、结束状态以及配置间隔大于 1 时各次抢占轮后的状态。只在有本地调度计数器的目标中列出 num_executed_steps 和 last_prefill_step。held_chunks 计跳过的在跑分块次数，held_heads 计因间隔停止等待准入的次数。

## 输入与执行

- 单机同步调度，llama-8192 的离线给词，P32 或 P64，可用页数 1 至 2^26，最大槽数不超过 2048，预算不小于槽数且不超过 65536。单条请求的提示和全部输出之和至多 min(65536, 页长×可用页数)。大池会增加内存开销。页长由输入配置指定，二进制协议同时校验编译页长。V30 更换了内部协议，请配套重建同名的两份程序。
- apc 和 full_isl 独立开关。启用整序列准入时，当前序列包含提示和已经交付的输出。命中最多复用当前长度减一之前的完整页。仅活跃命中页抵扣空闲需求。重复键保留首副本选择与各自引用计数。匿名页优先重用，已缓存页按释放顺序回收。
- config.policy 默认为 `fcfs`。此时请求 priority 只能为 0 或省略。等待按提交顺序，缺页从运行队尾逐出，逐出者回到等待队首。选择 `priority` 时每请求可设有符号 32 位整数 priority，默认 0。等待者按（priority，首次入队序号）升序取，重入保留原键。运行者仍按准入顺序先调度。新到高优先级请求要等到有准入机会。只有运行者申请页失败才逐出运行集合中键最大者，允许撤回本轮更早的授予，退回预算并释放页。申请者本次重试的授予量保持不变。自逐出结束运行者扫描。发生逐出的轮次不准入。
- config.long_prefill_token_threshold 默认为 0，表示不另限长。正整数上限为 min(65536, 页长×可用页数)。`0.30.0` 对每轮每人均限长，含独自到达或独自继续的请求。其余三个目标在轮首运行和等待合计只有 1 人时解除限长。以回执 fast_runtime.single_prefill_exempt 为准。等待者先扣除命中位置，重入者要重算的已交付位置也受限。整长准入仍检查当前全长。
- 每次 run 启动独立子进程并使用冷池。只有原始请求、时钟、配置和父完成边经二进制管道传入。多父子任务的释放时刻是各父实际完成加边延迟的最大值，同刻按输入序处理。到达落在轮中时，提交发生在下一轮开始。依赖子请求须将输入 arrival_ns 设为 0。ID 保留整数或字符串类型。
- step 为每个工作轮一次正整数纳秒费用，混合轮也只计一次。linear 的费用为 base_ns + P×prefill_token_ns + D×decode_token_ns + K×decode_kv_ns。按授予前已算位置是否小于提示长度分类。P 为该类授予总位置，D 为其余请求数，K 为其余请求授予后的上下文总长。时间限制同公共精度域，低于 2^21 秒。
- 仅在所有活动者逐轮各得一词、期间无结束且有足够页的区间做快进。下一次到达截断合并。队列非空且未满槽时逐轮调度。跨页段按开页和发布先后维护缓存。下一轮即使抢占也从已经物化的状态正常执行。这里没有原生工作器的补页协议。

## 如何读回执

effective_config 与 fast_runtime.config 来自 C++ 实际配置，fast_runtime 还给出队列类型和计价项。queue_keys 按实际提交顺序列出 [原始 ID, priority, 首次入队序号]，序号从 1 开始。fallback 为 null，无法合并时仍由 Fast 自行逐轮计算。

逐人 token_ns 和 output_ids 来自 C++ 每次交付时推进给定脚本。脚本不预测模型将生成的词。重算旧上下文不重复交付。hit_tokens 为首次准入命中位置数，审计下 admission_hits 依次记录每次成功准入的 [时刻, 命中位置数]，cumulative_hit_tokens 为各次总和，computed_tokens 为累计实际授予。失败探测不算准入。

审计 steps 的 grants 按执行顺序给出，victims 为实际抢占顺序。new_blocks 为新领取页数，不含已缓存页的再次引用。free_after_alloc 和 free_after_finish 分别为本轮完成授予和完成退出后的空闲数。压缩轮的逐词时刻、授予与增页由段内成员、相位和时钟展开，整段页需求与逐轮展开核对。Fast 维护物理页的逻辑等价关系，不输出原生块编号或工作器张量。

抢占撤回的授予计入 revoked_grants，位置数计入 revoked_tokens。审计回执顶层 withdrawals 按实际撤回顺序列出 step、id、tokens、new_blocks，后两项取自被撤回的原授予和实际开页，成功授予但未开新页时记 0。撤回不计入最终授予、计价或输出。steps 中的 new_blocks 保留撤销前已经领取的页。按分配时发布完整页的规则，重入时看到的前缀可以包含本轮撤回的区间。只发生抢占的轮次保留 victims，grants 为空，虚拟时长为零，linear 的 price_shape 为 [0,0,0]。

logical_steps 含实际执行轮 executed_steps 和零授予控制轮 empty_steps，schedule_calls 是实际进入 C++ step 的次数。min_free 为每轮发出授予后、退出释放前的空闲页最小值，含无释放合并段的末值。另见 macro_steps、covered_steps、cross_jumps、cross_publications。引擎循环墙时 engine_ns 包含段和逐词记录及审计开启时的轮输出，不含创建输入索引和最终逐人 JSON 写出。child_cpu_ns 和 child_peak_rss_kib 采样于子进程写完主体后、退出之前。用户入口的 invocation.wall_ns 还含 Python 编解码和启动，python_process_ns 不含子进程。虚拟延迟与这些运行成本分别解释。

## 来源

源自作者的 KVSim CPU 模拟器、V11 执行内核及 ServeFold V24-dev.21，使用 V25 交付中保存的工程源码。保留 kernel.hpp 的 Input、Pool、请求与事件表示，改造 sim.hpp 的 Engine 时钟、可观察提交与逐词记录，新增 main.cpp 的完整前缀索引和 CrossPool 适配、receipt.hpp 的观测协议及 Python 入口。此处直接实例化 Engine 的相位统计和跨页发布路径。旧版双阶段费用与旧模式 110 的结果不可作为本版证据。未链接外部模拟器，未附第三方模型，沿用原项目的权利归属。
