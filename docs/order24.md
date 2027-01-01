# 同一张分项表选在途策略和 D 顺序

在包含 F26、C27、D26 的安装中，用新的输出目录执行。只需 CPU，样例约 18 人。以下命令从安装目录 sf 的父目录开始。

~~~bash
P="$PWD/sf/libexec/servefold"
Y="$PWD/sf/bin/python"
S="$PWD/sf/bin/servefold"
X="$P/examples/f24"
"$Y" -IB "$P/python/order24.py" "$X/order.json" study
"$Y" -IB "$P/python/order24.py" "$X/order.json" study --verify
"$S" study24 replay study/batch --selection study/selection.json --out audit
"$S" inspect24 audit/full --id r16
~~~

第一条读取历史 [价格表](device24.md) 及设备声明，检查整个可能的 P 宽度范围，计算一次候选共用的价格。原始输入摘要、价格表与设备文件的逐字节摘要都参与定价摘要，写入 batch24 的 base.source。四臂仅变 inflight_kv 和 d_order，均走原生 fast。每臂按实际授予重算 P、D 与实际发页，再同原生表核账。--verify 重验原配置、标定、同版收据、账本和两个选择文件，不再执行模拟。保留输入和结果整个目录。

- study/pricing.json 给出样本和费用来源。P 的 prefill 计入 P。P 尾段、打包和传输余数计入固定开销。实际发页按页付费。D 在首轮结算验证、发布、注册与首词，余下三轮分别结算。时钟取整余数随首轮付。释放、排队、链路竞争和等待发布分别处理，重发后合并的页已付过。
- study/order.json 要求全员同时满足两道时限，再按 PD 页数最少、输入顺序选。service_ns 是各项服务量之和。各臂的时钟、请求明细和变更在 study/batch/arms 与 study/batch/comparison.csv。只要一臂异常即 incomplete，没有全过臂则 infeasible，两种情形均无 choice。
- study/selection.json 是公共 study24 在 100% 门槛的选择，同工人数、同达标人数时取先列者。样例两套选择都是 wait-reserve。如改题后两者不同，改用 study24 replay study/batch --arm 臂名 --out audit 重放 order.json 的 choice。出现拒绝或无 choice 时先看错误与各臂结果。

## 读数

18 人同时排队，最后一人晚 300 ms。r6 和 r16 为私有，其他人共享前 11 页。首词 5.2 s，末词 5.5 s。每人输入 546、输出 4。P、D 各一台，容量各 288 页，B1，主机页为 0。P 每轮释放，D 按页预留，出口按 shared 分享。收齐优先时 r17 先于 r16 进入 D，r16 首词 5353079323 ns 超时。预留优先时 r16 首词 5071078925 ns，r17 相对首词 5053079323 ns，二人均合格。两种顺序的全窗结束同为 5424118396 ns。只看完工时刻会漏掉这次选择。

|控制|达标|实传页|发送后合并页|
|---|---:|---:|---:|
|wait-ready|17|465|0|
|wait-reserve|18|465|0|
|repeat-ready|17|476|11|
|repeat-reserve|18|476|11|

## 改题与证据边界

复制 order.json、target.json、profile.json 到同一目录后编辑。保留 requests 观测、host_pages=0 和两个 SLO，让工具填入 d_order 与 inflight_kv。wire 可指定 clock 为 q24 或 fractional，计时精度由 C27、D26 及后续实现决定，价格保持一致。勿在 batch24 中直接加 pricing，批量计划要先完成同价解析。改 key_pages 为 12 会令可能的 P 工作低到 354 位置，扣去后缀后 KV 352 低于 368 下界，运行前即拒绝。

原始依据是两张 4090 上的预制分项主机时钟。546 冷 P 有一次记录，544 KV 远端有 15 条，各段中位给出固定时钟。热 P、按页线性载荷、共用链路、顺序与整窗选择都是推算。例中 proportional 把 370 位置热 P 定在 119264258 ns。把 pricing.reuse 改为 flat 或 cold_at_remaining 后，四臂均过且同发 465 页。原先选出的 wait-reserve 在这三个假设下都可用。部署前还需核实本窗持续 D 服务时间，单靠 P 热价不能保证全窗达标。

## F27 增加末两人判定

沿用上面的 study，不启动引擎。第一条以回执中倒数第三人末词作为 D 的下一个空闲时刻，第二条假设这个时刻变为 4.985 s。始终保持前人达标、到达与顺序不变、末两人已就绪且 D 连续服务。可用同一时钟下观测到的空闲时刻替换示例值。

~~~bash
"$Y" -IB "$P/python/tail24.py" "$X/order.json" "$X/samples.json" study
"$Y" -IB "$P/python/tail24.py" "$X/order.json" "$X/samples.json" study --slot-ns 4985000000
~~~

每人从同宽度原始记录取一整条 D 首轮与后续用时，两人共 15 × 15 种配对。这些是有限情景。先复核原选择、实测表和两个末位的物理就绪，要求独立提示、前序全部达标、无取消、无工具、无插值。若前提变化，需换用新回执。

|末两人顺序|全部配对均过的最晚空闲时刻 slot_all_ns|仍有配对能过的最晚时刻 slot_any_ns|
|---|---:|---:|
|r16 再 r17|4974889226|4995647598|
|r17 再 r16|4676936586|4720438333|

早于或等于左界返回 all，超过右界为 none，其余为 unresolved。同一顺序下，固定前缀达标且末两人已就绪时，4.860117600 s 可直接选先 r16。4.985 s 时先 r16 仍有机会，检查其实际首词是否在 5.2 s 内即可决定。这一臂 first_alone_decides 为真。r16 首词后最多还有 73680726 ns，r17 首轮最多 225110774 ns，二者之和比 300 ms 到达差还少 1208500 ns。两人的末词时限也有余量。若实际时钟超出上述范围或中途空转，需实测末两人后续时间。

计算对每人使用绝对时限 F、E 和每条记录的首轮 f、总服务 d。先求第二人最晚开工 min(F−f, E−d) 在样本中的最小和最大值。对第一人的每条记录取自身最晚开工与第二人界限减本次 d 的较小者，再取对应最小和最大值。只需线性扫描，保留同一人的首末词相关性。
