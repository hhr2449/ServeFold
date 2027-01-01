# 两种因素共同改变选型

观察一道只差 1 ns 的部署决策。输入为三个合成请求，一台预填工作者和一台解码工作者，一条 1 GB/s 共享链路。r0、r1、r2 分别在 0、9、18 ms 到达，各自传 3、4、1 页，每页 500 万字节。三人都须在各自到达后的 92,500,000 ns 内看到首词并交付末词。这个门槛来自已看到的差异，专用于检验边界。

从安装目录的上一级运行。用新的输出目录。

```bash
SF="$PWD/sf"
P="$SF/libexec/servefold"
S="$SF/bin/servefold"
"$S" batch24 --config "$P/examples/study24/cross.json" --out four --implementation fast
"$S" study24 pick four --percent 100 --out answer.json
"$S" study24 replay four --selection answer.json --out detail
"$S" inspect24 detail/full --id r2
"$SF/bin/python" -IB "$P/python/audit_study24.py" --batch four --selection answer.json --percent 100 --policy repeat --detail detail
```

|候选|只在已就绪的人中选取|链路计量|预计达标|
|---|---|---|---|
|ready|先确认|默认 q24|2 人|
|reserve|先预留|默认 q24|2 人|
|fractions|先确认|显式 fractional|2 人|
|both|先预留|显式 fractional|3 人|

先确认的规则会让 r2 先上解码器。r1 的总时长因此超过 101 ms。改用 reserve，r1 可以提前完成，r2 则刚好落在门槛附近。q24 使用有限定点精度，这道题的三路共享使 r2 晚了 1 ns。fractional 保留分摊后的分数余额，按相同速率推进至下一事件，得到 92,500,000 ns。该时限包含端点。两项同改才使三人都合格。

answer.json 的 live 记录各臂通过人数与排空，settings 说明实际的 d_order 和 wire_clock。四个候选共用一次输入编码和一份 requests.kvt，各有独立的运行状态。detail/full 由 winner 的配置重算，只打开 full 观测与逐帧审计。查看 four/arms/NAME/attempts.csv 的 arrival_ns、ready_ns、decode_ns、finish_ns，或加一次 study24 replay four --arm reserve --out prior 将临界臂单独展开。

分数计量的每跳分母上限是 64 位，扩分后的工作量上限是 127 位。超出支持范围须报告执行失败，此时动态候选不完整，不能把已跑出的最好结果当作最终推荐。切换时钟属于改变输入，需在新批次明确标注。
