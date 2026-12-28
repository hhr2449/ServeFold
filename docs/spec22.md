# 在线宽度干预、计费与回滚

在 Linux 本地安装目录 sf 的上一级执行。无需网络、权重或额外依赖。输出目录应尚未创建。

```bash
S="$PWD/sf"
P="$S/libexec/servefold"
sdk() { "$S/bin/python" -I -B "$P/python/intervene22.py" "$@"; }
"$S/bin/python" -I -B "$P/examples/v21/spec_inputs22.py" input
sdk sweep run input/study.json live input/choices.plan share forks
sdk sweep run input/study.json live input/choices.plan warm replay
sdk sweep compare forks replay
sdk sweep impact forks 2
sdk sweep generation forks 2
sdk sweep restore forks 2 changed
```

本例有 5 个请求、两台 P、一台 D、两条链路、一次工具超时重试和一项后继。每行改变一次基线派发，计划顺序决定臂号。第 2 行 `1 0 width scalar` 在 9 ms 保持原派发，令请求 1 的第 0 次尝试采用逐词策略。第 6 行 `0 0 1` 改派请求 0 到 P1。每臂从自己的切点继续，未收到下一轮结果前选宽。warm 从未派发的解析状态重新走完所有事件，cold 重新读取输入。compare 逐文件和影响报告核对。restore 按已验证的字节范围物化一臂，不启动模拟器。分步中断恢复另用 paired-resume。没有回执的 sweep 不能当作完成结果。

参考运行有 7 臂、294 个逻辑文件。臂 2 排空从 52.780238 增到 82.648148 ms，请求 0 的后继从 52.780238 提前至 52.407995 ms。臂 3 与 5 更换规则后实际授予不变。通过 impact 看受影响请求及最早变化的表，通过 generation 对照独立复算的逐步标签、账本和批次。给部署策略排序时，使用所有请求都按指定策略运行的独立基线。

## 输入与输出

```text
tokens 0 16 16 16 994 442 998 16 16 16 16 16 16 16 16
plan 0 0 4 0 0 714 16
ngram 0 0 99 prefix hold 16 16 16 16 16 16
```

plan 依次是逻辑号、尝试号、最大验证宽度、预设命中数 0、随机停止率 0、种子和首词。ngram 给出逻辑号、尝试号、EOS 标签、规则、持页方式和从第二个词开始的目标带。仅退休时可读目标。需要足够标签形成末轮原始返回，可能超过最终长度。若只有截停的可见标签，不能推断被截掉的原始 bonus。缺少验证标签时中止运行。同一组对照应使用同一目标带。该接口描述给定目标下的资源与时序，无法自行预测未知目标内容或不同采样路径。

|规则|决定当前提案的依据|
|---|---|
|scalar|只验证一个目标位置|
|fixed|填满固定宽度，无匹配的位置用标签 0 补齐。输入应将 0 留作占位|
|prefix|可见前缀末尾 1 到 3 词的最长匹配，取最早出现的后续，未命中则逐词|
|once|仅首次解码允许 prefix 提案|
|adaptive|已见匹配少于已验证草稿一半时至多起草 1 词。竞争者在场且空页至多 1 时限制在已持页内|

授予前的首个调度探测冻结宽度。受阻的轮次保留原提案，实际发出后才收费。P 输出首词，D 验证宽度等于草稿数加一个目标位置。全收时末位为 bonus，首个拒绝后为纠错，零草稿为普通目标。原始接受数 raw_hits 可高于发出的接受数。终止时先按 EOS 和上限截断。仅提交已发出的输入，最新发出的尾词待下一轮计算。截断和拒绝均可能造成已付但未交付的验证位置。generation.rejected 计已起草但未作为接受词发出的数量，原始拒绝另取 drafted−raw_hits。旧 lookup 仍沿用全宽提案合同，两类接受数应分列。

- drafts.csv 记录首次探测时间、其他请求数、可用页、已见反馈、实际提案数量、原始返回、已发 bonus 与普通词，以及物理持页。lookup.csv 只含真正提出的草稿。
- steps.csv 为逻辑序列的页跨度。staged.csv 为物理持页。hold 保留高水位到终止，trim 在每步立即归还空页。终止时 held_after 为 0。共享页按引用释放，不能把每个请求的持页简单相加。已退款位置与实际释放的页数各自计量。
- verification.csv 的目标成本覆盖整批验证位置，草稿按实际提案位置收费，普通目标和 bonus 不收草稿费。共享批次只报整批代价。示例采用位置价格和合成纳秒，无法据此直接估计设备墙钟。
- switches.csv 只记录单次宽度干预。可见性、动作、后续派发和资源分别比较。声称复现应保留同一包身份、输入和计划的回执。

C25 审计新增 rollback_unpinned 与 terminal_unpinned，分别统计非终止回滚和最后一步解除的序列页引用。已有解码步的等待中止另列 waiting_unpinned。这些引用数不能直接换算为池内新增的空闲页。早期回执的 released_pages 始终是逻辑页跨度之差。审计复算提案、已见接受数和已选宽度，探测时间必须落在前一步退役之后或同刻，且不晚于本步启动。当前排队数与空闲页来自调度事件，load_check 为 recorded_probe。

## 独立单池对照

```bash
"$S/bin/python" -I -B "$P/examples/v21/spec_pool22.py" "$P/examples/f22/pressure.json"
```

该核按同步单池、16 词每页、单一前缀命名空间、无切块及非约束批量上限重建授予、留页、抢占、重算和完整页共享。仅在授予后读取目标。完整前缀在其所有者下一次调度可见，已释放页在被覆盖前仍可命中。若仅给可见词，Python 的 committed_only 只可核对后继可观察量，未知的末轮原始返回及游标置空。分离式 PD 例沿用 P/D 各自调度，容量不足可终止请求。PD 不套用单池抢占时刻。
