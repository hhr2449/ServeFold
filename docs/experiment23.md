# Replica studies / 多副本选型

With P set to the installed libexec/servefold directory and S to the installed bin/servefold, start in a new working directory.

~~~sh
"$S" experiment --config "$P/examples/experiment23/study.json" --out study --stop-after-development
cat study/development.json
"$S" experiment --resume --out study > study-result.json
"$S" experiment --replay study --out independent
"$S" j1 --config "$P/examples/j1_23/study.json" --out boundary
"$S" j2 --config "$P/examples/j2_23/compete.json" --out split
~~~

The same API works from the installed bin/python -I.

~~~python
from pathlib import Path
import servefold as sf
p = Path(sf.__file__).resolve().parents[1]
result = sf.experiment(p/"examples/experiment23/study.json", "python-study")
print(result["development"], result["windows"][1]["locked"])
print(sf.replay23("python-study","python-replay"))
~~~

Open study/report.html. The two windows each start cold from their own first arrival. The first window locks one choice by minimum allocated replica time, in declaration order for equal costs. A window passes only when the same required number of people meet both inclusive limits. Each planned request stays in the denominator. A capacity failure excludes a deployment even if slo_met is true. See capacity.json for a 4/5 counterexample. Charges are replicas × simulated time from first arrival through drain in ns. The study uses the synthetic position clock. The retrospective comparison has access to every window. It cannot revise the development choice. The alternative is excluded from both rankings.

## A later request can change an earlier one

~~~sh
"$S" experiment --config "$P/examples/experiment23/inflight.json" --out in-flight
"$S" experiment --verify in-flight
~~~

Open in-flight/report.html. In window 1 the first two arrivals publish different two-page prefixes. Both paths end at label 7. Their first labels differ, so the final pages cannot be shared. Two later arrivals ask for opposite prefixes at the same time. One dispatch changes bandwidth available to the other. The source rows and local IDs are in w1/input/ids.csv. The earlier arrival can be affected even when its own dispatch has not changed. Compare the link slices and the earlier_dispatch_affected column in w1/impact.csv.

The candidates in this example use only recomputation or always copying when permitted. To try an estimate, add a candidate and set transfer.policy to estimate or batch. The estimate observes the present link. The batch rule also considers overlapping local work. Neither knows future arrivals. The optional cache value recycle frees generated private pages on completion. The default native policy keeps the original page release order.

Use experiment --verify DIRECTORY or servefold.verify23(directory) to check the frozen configuration, development choice, programs, plan digests, reports and raw evidence in an unmodified trusted study. This reads files without re-executing. Use --replay to also reproduce the outcomes. Move the whole study directory when relocating a run.

## A contended link and a missed deployment cost

Run the same experiment command with pressure.json in place of study.json. Two 49-token inputs publish opposite three-page prefixes. With candidate copy, two transfers between the replicas overlap at 8 ms. Inspect w1/cells/copy/slices.csv at 13,999,999 ns and 14,000,000 ns. The receiving replicas cannot use the remote pages until publication. Look for request 2 and its successor in w1/impact.csv. An identity override in w1/same checks whether forcing the original assignment changes later outcomes or resource events. Only the annotated action may differ. Open w1/alternate to see the effect of the actual override.

压测输入两窗各 12 人。对比时先读 w1/input/ids.csv 的全局源行 14，再查 w1/cells/copy/decisions.csv、views.csv 和 slices.csv。干预前资源事件数由 equal_events_before 给出。使用 capacity.json 可核实 5 人中有一人装不下时，即使达标人数占 80%，候选仍标记 incomplete 并退出排名。

## Inputs

Use a local CSV or the pinned Qwen B file accepted by [ingest](ingest20.md). Set trace relative to the JSON, format to csv or qwen-b and windows to non-overlapping zero-based start/limit pairs. For CSV use request_id,arrival_ns,input_length,output_length,prefix. Order by time, keep equal-time rows in order. Prefix entries are space-separated 32-bit labels for complete 16-token pages. Keys match by the entire prefix path. Specify an ordered list of candidates with distinct ASCII names. Each uses [J1](j1_23.md) fields pool, route, model=position and optional transfer. Omit transfer or set ns_per_page=0 for no transfer. The SLO fields ttft_ns, e2e_ns and required_percent are integers.

An optional intervention binds one zero-based window, candidate, exact external_id, optional source_row and destination instance. Check wN/input/ids.csv. Local request IDs restart at 0 in every window. A source_row is a zero-based data row in the original file, excluding the header. Use prepare23 to locate IDs before selecting an intervention. Use experiment with a new output directory after editing the plan.

## Recovery and evidence

A study stores normalized arrival rows, original-ID maps, packed inputs, the frozen parameters and program digests. Reuse --resume for a partial directory only. Each committed cell is checked before reuse. A completed directory is immutable input to --replay. Replay regenerates the simulation and checks native request, event, queue and transfer files and the decision. Keep the same code, binaries, and Python. Archive the whole directory for private use. It contains the input IDs and workload. The independent simulation does not rerun conversion from a full public dataset.

## 中文操作说明

inflight.json 由三窗合成输入组成。第 1 窗同刻发出的两笔传输竞争链路。改派后一人时，先派发且未完成的另一人也可能受益。按原始身份核对 w1/impact.csv 的 earlier_dispatch_affected 列，不能从干预编号向后截断。--verify 只读复核，--replay 从冻结输入重新计算。

先安装再执行上面的命令。study/development.json 保存第一窗提名，后续冷窗各自用真实到达顺序重新模拟。study/report.html 显示首窗选择、留出窗成败和事后比较。两项时限必须由同一人同时达到。未完成者占分母。合格者中选择最小副本占用总时间，平手显示所有候选，按声明顺序锁定首项。unsafe 指原选择在后窗失效，miss 指首窗无解但后窗有解。两个命令 j1、j2 分别提供共享传输的多副本回放和分离式服务，不能把二者的事件合并为一次执行。

单点干预绑定指定窗、候选与原始 ID。按 w1/input/ids.csv 关联原始行和局部编号，查看 w1/impact.csv、w1/alternate/events.csv 和 w1/cells/load/events.csv。只改一项派发，后续在线决策自行响应。新目录用于重放，原始 CSV 不再必需。不同构建、软件版本或输入请新建研究。原 research、online、study 接口保留。

## Optional Qwen B study

Use the complete qwen_traceB_blksz_16.jsonl from [the pinned public trace](https://github.com/alibaba-edu/qwen-bailian-usagetraces-anon/tree/5f7439c51ec248a0c585f7d90a41a6f57773b912). The importer verifies SHA-256 68e3f98e2d601d60d0abf4b89bc8a3654372abab7b1cde6373a13d0054379d59. No dataset is included. Do not redistribute local result directories without checking input rights.

~~~sh
"$S" experiment --config "$P/examples/experiment23/qwen-b.json" --trace qwen_traceB_blksz_16.jsonl --out qwen > decisions.json
~~~

This reproduces a selected comparison at three replicas. The four candidates combine least load or cache affinity and transfer disabled or enabled. The first 512-request slice starts at data row 149504. Later slices start at 151552 and 153600. Each speed divides integer arrival offsets from the first selected row and floors the result. Ties preserve physical order. Speeds are 1, 2 and 3 respectively. These are different populations and loads, so a difference between windows alone does not isolate the effect of arrival rate. For this hash-pinned trace only, a source_row can identify a request without typing its original ID. Check the resolved identity before interpreting the result. This retrospective comparison uses recorded output lengths and synthetic prices.

J1 advance23 can be omitted for the reference path. Set it per candidate to buffer for integer output buffering, span for eligible single-replica decode spans, or combined for both. A span cannot cross a page, an external action, a completion or a live transfer. Check identity.json inside each cell for the requested mode and span counters. Modes for online are documented [separately](advance23.md).

Qwen 示例在各窗首位归零后，以整数速度系数压缩到达间隔。原时刻保存在 ids.csv。--trace 的文件位置相对调用目录，配置内 trace 相对 JSON 自身。原始请求量、输出长度与页面均来自公开文件，链路价格均为合成。仅在已核完整摘要的 Qwen B 上允许仅给原始行号。

## A device-priced intervention

Use examples/experiment23/tp1.json in place of study.json. This four-request example uses the two calibrated TP1 execution prices, 144 pages per replica, a 12-request batch limit and a 384-position budget. The service limits are 300 and 900 ms, with 90% required. The control changes the third request from replica 0 to 1. Read w0/impact.csv for both this request and its successor. The model is a historical estimate of step time. See each cell's clock.json for observed bucket, interpolation and endpoint counts. It does not reproduce message delay or claim hardware validation for KV transfer.

Use one model for the entire study. The measured profile is limited to two replicas, 144 or 288 pages, the batch and position limits above, and no more than 2048 input plus output tokens per request. Transfer policy must be always. The reference implementation and buffer are valid. Span and combined assume the position formula and are rejected with this profile. The SDK and CLI bind the price table and its domain to the program fingerprint.

四人样例 tp1.json 中的时钟来源于两张 4090 的历史步价。仅运行模拟，查看 clock.json 可区分直接观察、插值和端点价。传输若启用仍为情景假设。原始 CSV 经校验，直接 j1 的 CSV 路径也保存 ids.csv。Qwen B 多窗从同一输入一次读取并核对整文件摘要，临时目录只保存选中片段。

## State feedback and separate controls

Set a per-candidate integer feedback_ns to delay dispatch reports after step completion. Zero means a step-end report, while omitting the field keeps immediate physical eviction visibility. This mode requires requests that can fit individually and disables cancellation, transfers, span and combined. The buffer writer is supported. See [J1](j1_23.md).

For a fixed position-clock workload [explain23](explain23.md) produces two natural runs and two post-hoc comparisons. Do not rank the post-hoc runs. [transfer-grid23](transfer_grid23.md) varies only the remote threshold. To independently review the packaged dual-GPU observations, run the [five-window review](holdout23.md) through servefold review23 with the installed examples/f23 directory. The five-window result uses a separate service model, input and device record.

显式 feedback_ns 仅用于不含取消和迁移的任务，采用参考路径或 buffer。explain23 的固定落点来自事后，不能用于部署，transfer-grid23 只改变单一阈值。review23 则重算另一次双卡预制 KV 设备留出，不与 J1 的时钟或阈值扫描合并。

See [diagnose23](diagnose23.md) to inspect a frozen policy and [paired23](paired23.md) to reconstruct proposals on two replicas from the installed package. Use [reprice](reprice23.md) in standalone J1 to perturb one quotation without changing the physical link. The [batch_alias switch](j1_23.md) is only available without transfer, cancellation or spans.
