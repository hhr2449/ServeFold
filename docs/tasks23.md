# Choose the right study · 任务导航

Install in a fresh directory. Set S to the absolute path to sf/bin/servefold and P to sf/libexec/servefold. Run each command in a new output directory. No GPU or network is used. Use sf/bin/python -I for the SDK.

## Follow a decision from one time window to the next

~~~sh
"$S" experiment --config "$P/examples/experiment23/inflight.json" --out lab > lab.json
"$S" experiment --verify lab
"$S" diagnose23 lab --window 1 --off compute --on reuse --request return-first --source-row 5 --out why
"$S" diagnose23 lab --window 2 --off compute --on reuse --request early --source-row 9 --out later
"$S" limits23 lab ceilings
"$S" experiment --replay lab --out copy
~~~

1. Read lab/report.html. The first window locks reuse. Under the same limits it passes only 2 of 4 in window 1. The price is replica count times the drain time. Ranking excludes unfinished workloads. No feasible candidate, a tie and an unmeasured outcome are distinct.
2. Open why/report.html. Request return-first stays on replica 0. Two simultaneous transfers make it miss the 6450000 ns target. Both natural endpoints match every original CSV. The two fixed dispatch paths are diagnostic only. See the original single intervention in lab/w1/impact.csv. Moving return-late restores return-first.
3. Open later/report.html. On a separate cold window the two arrivals are 600000 ns apart and the locked policy passes 4 of 4. The external ID changes. The local ID is 2 in both windows. Keep window and source identity together.
4. Inspect ceilings/w1.csv. A miss above the lower bound does not establish recoverability. Stay within the per-step budget and page capacity printed in ceilings/summary.json. The final replay uses the frozen workload without the original CSV.

## 任务、约束与可比结果

|要回答的问题|入口|适用域和限制|
|---|---|---|
|后窗能否沿用首窗选择|[experiment](experiment23.md) → [diagnose23](diagnose23.md) → [limits23](limits23.md)|同一时钟、外生到达、各窗冷启。四格只接位置钟、相同池和路由、默认推进、仅链路不同。人数上界不能用于实测价格或子请求到达会变化的任务。|
|改派是否改变子请求本身的到达|j1 的 parents 和 frozen|前者依赖真实完成，后者刻意冻结原到达。仅位置钟、原生缓存、即时反馈和普通或 buffer。禁同批别名、变价与区间跳步。冻结对照要求基准所有请求完成、到达表完整，不能同时取消。|
|哪些迁移门槛满足联合时限和成本|[select23](select23.md)，逐格材料见 [transfer-grid23](transfer_grid23.md)|选择器固定位置钟、纯外生。用 --verify 另付逐格复算代价。网格与选择器拒绝父依赖和延迟反馈。禁止把门槛复用证书挪到其他容量或模型。|
|静态轮询需要多少 GPU|[sweep23](sweep23.md)|配置给副本、批量和预算。默认阶段定价与固定轮询，目标含平均首词或每卡吞吐。不能按逐人首末词联合比例解释。整模报价另需配套价格和依赖。|
|同批命中和实际反馈是否对齐|[align23](align23.md)、[paired23](paired23.md)、[phase](phase23.md)|分别为给定实测时刻下的调度、封存预测比对、实测步价驱动的假设。不得把条件重放写成实时预测准确率。|
|在线 P 和槽位改变 D 的优先级吗|[j2](onlinepd23.md)、[review23](holdout23.md)|j2online 是分段历史定价或合成预测。review23 核的是预制双 KV 包与本地请求的串行实测。两者没有共享真实在线 P。|
|独立链路估价能否选错部署|[j2 原生多流](pdcompare23.md)|比较 shared-fit 的独立与共同出口反事实，读 fit/impact.csv。使用合成时钟，区分先占接收页和最终可见。|
|是否值得实测第二臂|[budget23](budget23.md)|--decide 只读菜单。可给定第一次实际观测再决定。全表回顾读取已揭盲结果，不会运行设备任务。|
|已有研究如何迁移|[research](transfer22.md)、export、replay|保留原版安装环境和冻结输入。旧双窗按原格式处理。新版本另建目录，不改已有收据。|

## Completion-driven requests

~~~sh
cp -R "$P/examples/j1_23/parents" parents
( cd parents && for x in base live frozen; do "$S" j1 --config "$x.json" --out "$x" || exit 1; done )
~~~

The six physical rows in tree.txt start with a tree ID, arrival floor in ns, prompt length, output length, parent count, parent ID / delay pairs, then the prefix length in pages and page labels. Use the example as a template. The live arrival is the later of the floor and the last required parent completion plus its edge delay. Physical row numbers identify requests throughout. A failed parent can block descendants. Inspect arrivals.csv and decisions.csv.

Compare parents/live/arrivals.csv to parents/frozen/arrivals.csv. Both runs override request 2 to replica 1. Live request 5 waits for parent 3. Its frozen arrival is 4141003 ns too early. A frozen dispatch study cannot establish closed-loop behavior. This comparison has its own input and is independent of the earlier four-cell analysis.

## Look for an indirect consequence

~~~sh
"$S" experiment --config "$P/examples/indirect23/input.json" --out queues > queues.json
"$S" diagnose23 queues --window 1 --off local --on copy --source-row 7 --out indirect
~~~

The selected request has no transfer. Read the last section of indirect/report.html. A previous transfer changes when another request leaves the queue. The earlier of two simultaneous dispatches then sees different queue lengths. Both dispatches change. See [the independent snapshot check](queue_delta23.md).

For a parent intervention, [compare three paths](parents23.md) with one command. The [four-request example](reversal23.md) shows why reusing original release times can reverse a choice. For a large static graph, [workflow22](../experiments/workflow22/README.md) has a separate --graph23 mode. That kernel does not take explicit KV transfers, overrides or user callbacks. It is separate from the J1 experiment and the threshold selector.

For device evidence, [fit a profile](fitclock23.md) and [account for transfer and decoder times](overlap23.md). The fit uses only development observations. The resource audit uses the same host observations as review23.

## When some requests never start

[Compare timeout and rescue](rescue23.md) by request ID. In the timeout case two blocked children have no arrival to reuse. Do not rank these arms by drain time alone. Pass tree text directly to J1 for per-line validation. Every nonempty line represents one request and must contain its own count and labels.

[Allocate a second uplink](pdcompare23.md) under shared link contention. Check qualifying_ties and order_affects_slo before using a tied independent estimate. Each arm's folder identifies the executed evidence, even when controls share a result.

[Audit several POLARIS steps](../experiments/workflow22/cohort23.md) after the workflow. This optional external-data path needs Python 3.11+, and preparation from Parquet needs PyArrow. Use --labels23 for shared POLARIS inputs. The pooled target counts people across all steps. The stricter each rule requires every step to meet its own target. --lock separates the initial selection from later evaluation.

## 换成自己的请求 / Start with your own requests

~~~sh
"$S" guide23 --copy my-study
"$S" experiment --config my-study/inflight.json --out trial > trial.json
"$S" diagnose23 trial --window 1 --off compute --on reuse --source-row 5 --out why
~~~

先用原样例定位影响。换数据时修改新目录中的两个文件，用新输出目录运行。也可传 --trace 指向当前目录中的 CSV。首行保留 request_id,arrival_ns,input_length,output_length,prefix。到达时刻用整数纳秒、按到达顺序排。prefix 填已知的完整 16 词页标签，用空格分隔，只有从头连续相同的路径共享。未共享可留空。每窗对应连续数据行，start 从零计且不含标题，limit 是人数。按顺序放置互不重叠的冷窗。首窗选型，后窗复核。按两项纳秒上限与 required_percent 计算同一批人联合通过的人数。

For selection alone, remove intervention. Otherwise, update window, external_id, source_row, candidate and instance together. Check trial/w1/input/ids.csv before diagnosing a changed person. Window, source row and replica are zero-based. Update --source-row and candidate names in the command when changing the data. A user-defined cold window cannot represent feedback from a parent. Supply parent edges to J1 using the [tree example](parents23.md) instead.

对照 [budget23](budget23.md) 的 --explain capacity conv15031 可查同一人在首词和末词上的预测偏差。两列分开达标不保证同人联合达标。该入口会读取实测结果，只能用于事后分析。J2 的 masked 样例则把价格变化与共享链路排队分开，终点选择相同也可能藏着两次反转。

## Verify the input assumptions

* [只有训练组长度时如何选池](../experiments/workflow22/packed23.md) · Use workflow23 packed with standard-library JSONL, Python 3.11+. The four groups contain ten requests. A group waits for every member of the preceding group on its lane. Group labels model sharing within a prompt. Cross-group sharing is unknown.
* [WEKA page paths](../experiments/workflow22/paths23.md) · --paths23 encodes a shared input for the built-in engine. --graph23 changes graph execution. Neither is automatic. For Parquet run the packaged workflow.py with a separate Python 3.11+ interpreter containing PyArrow 25. An isolated install does not see the system interpreter's packages.
* [Audit an old replay](check_tree23.md) · check-tree23 finds the earliest order or time conflict with a given tree. Without a saved state, rerun from the beginning. [Joint deadlines](slo_tree23.md) · slo-tree23 ranks complete interventions by served count, drain and traffic. It does not change the policies or rerun them.
* [Inspect the price assumptions](fitclock23.md) · A TP1 profile is unsuitable for TP2 even at a familiar batch shape. Inspect the declared platform before fitting.

## Can the earlier recommendation be recovered?

With [trusted frozen controls](recover_tree23.md) from J1, use recover-tree23 base.json frozen.json --ttft-ns 6000000 --e2e-ns 12000000 --out corrected. Keep the config and its same-name output directory together. Use a validated KVT1 tree. For an unbound external CSV or a cancelled request use check-tree23 only. The release audit cannot reconstruct missing decisions.

In the [observer study](observer23.md), identical network commands can lead to different deployment choices. Follow first_slo_change from the request to the page release, then to the transfer and the other user of the link. In [offline J2 analysis](pdcompare23.md), name the original comparison folder, not a copy of just its scores. Keep the bound plans, input, identities and physical tables. Older unbound results must be regenerated to recover trustworthy names and attribution.

## Distinguish three kinds of evidence

* [frontier23](frontier23.md) reads an existing sweep23 folder. Use --through loose to ignore later queries in the example. An unresolved interval lacks evidence because the search stopped early. It is different from a proven infeasible interval. The limit is a mean first-token bound. Experiment uses per-person joint deadlines.
* [check-tree23](check_tree23.md) may return barriers_only with all arrivals on time. Reordering physical IDs can change which page is evicted when two transfers finish simultaneously. Reuse requires the original native tree, executable, physical IDs, effective configuration, action, cold state and clock.
* [paired23](paired23.md) can score a fitted candidate against archived measurements. A previously seen batch shape may have a different context length. Check the coordinates with fitclock23 before interpreting time error.

## Intervene on a training sample

After workflow23 packed, run [tree-workflow23](tree_workflow23.md) with one external sample ID, a baseline cell and a destination replica. It checks the decision receipt, aligns the two baseline tables and moves into the J1 parent engine for the action. Only group-shared prompts are accepted. Use [the complete examples](recipes23.md) for separate J1 and J2 controls.

WEKA uses a fixed graph inferred offline from complete sessions. Overlapping work can depend on a parent's dispatch time instead of waiting for the parent's completion. See [input assumptions](../experiments/workflow22/README.md).
