# 精确统计与离线复查

对固定到达、输入和输出长度、调度策略、计费表执行一次模拟。精确性以所选时钟和行为语义为参照。4090 标定表的长度界限为 2048，analysis.json 的 length_domain 给出按提示及有效输出总长度统计的域外人数、首个 ID 和 outside2048.bits 摘要。第 i 个人对应第 i/8 个字节中从低位起的第 i%8 位。这个检查不能保证批形状有实测覆盖。

## 输出选择

- `simulate --config CONFIG --out OUT` 保留逐请求明细。对配置搜索可用 `search --config CONFIG --out OUT`，表中 ordinal 为从 0 起的原配置顺序。复用格由 reuse.json 指回来源。
- 加 `--summary-only` 保留完整指标和选型。默认集群执行在请求完成时直接统计，无需写出再读回请求表。配置显式要求的路由明细仍保留。PD 与超出有符号 64 位表示的逐请求 TPOT 有理数上限可走逐行路径。
- 比较统计成本时，`--analysis csv` 使用完整 CSV 及有界内存的外排参考过程，`resident` 使用原输入存储和原生精确统计，`buffer` 使用紧凑输入，先在内存按 ID 保存每人的三项数据，排空后再统计。这三种运行均使用相同的服务规则。
- 单格集群的 `--analysis archive` 还保存可重新判定的数据。文件 000000/latencies.bin 按连续原请求 ID 排列，每人 20 字节，小端有符号 64 位 TTFT 和 E2E 纳秒、32 位实际输出长度。latencies.json 绑定原输入摘要、版本、配置、指标和数据表摘要。移动时保留整个结果目录。此表省略调度和资源时间线。需要追溯抢占或命中时也请保留逐请求 CSV。

## 有界内存分位

`--analysis inplace` 只分配每请求 20 字节的紧凑结果表，依次按 TTFT、E2E 和 TPOT 在同一表上选秩。它在排空后改变行顺序，不生成可重查的二进制归档。用户显式请求的逐请求 CSV 仍在完成时另行输出。

使用集群 `--analysis bounded` 可限制用于分位选择的内存。它使用匿名临时文件，每行 20 字节，按完成次序写一遍，选择时按需顺序重读，退出时自动关闭。分析文件中 spill_bytes 为逻辑写入量，spill_passes 为完整读取次数。请预留临时盘和系统页缓存。工作内存还包括输入、模拟器状态和每个 ID 一位的校验表。

每项分位只保留目标区间内最多 131072 个候选。分布密集时，按值的高位向下分段计数并缩小区间。TPOT 分母最多为 524287，任意两个不等的 TPOT 相差超过 2⁻³⁸ ns，故按 2⁻³⁸ ns 展开成整数后不同分数仍有不同的顺序码。最终输出取原分数约分，单个请求的判断在写临时文件前已完成。

## 判定规则

配置中的 slo 对象和 recheck 的 JSON 文件保留会改变边界的十进制数原文。在 Python SDK 中请用十进制字符串或精确分数表达超过浮点精度的门槛。已经传入的二进制浮点值按其十进制显示值解析。

TTFT 从发送到首个输出，E2E 从发送到最后输出，TPOT 为 (E2E−TTFT)/(输出长度−1)。只生成一词时不参加 TPOT 分位且无需满足逐请求 TPOT 限制。如果所有请求均为单词，指定 TPOT 分位上限将判失败。最近秩按升序取第 ceil(p×N/100) 项，支持 50、90、95、99。保存 TPOT 分子和分母，判定使用精确值。

逐人 ttft_ms、e2e_ms、tpot_ms 须同时通过，min_rate 为这些请求占全部的最低比例，缺省 1。p90_ttft_ms 等为总体分位限值，各自判定。min_tokens_s 对全部输出和首发至末完成的总时间判定。各上限允许相等。可用字符串表达精确分数。

~~~python
from pathlib import Path
import servefold as sf
p = Path(sf.__file__).resolve().parents[1]
sf.simulate(p/"examples/api18/cluster.json",out="frozen",summary_only=True,analysis="archive")
print(sf.recheck("frozen",[{"min_rate":"19/20","ttft_ms":50,"e2e_ms":100},
                           {"p95_tpot_ms":"7/3"}]))
~~~

recheck 只改变验收标准。若阈值参与了路由或改变了生成行为，需修改对应配置并重新执行。摘要与重查结果的完整性校验依赖可信的原始清单。
