# 从设备原始时刻到接收选择

在安装根目录的上一级操作，已有安装名为 sf。live24 的 pricing、分组和按人对账可用 i14。以下新导入需含 F23 的安装包，repeat 需同时含 C23、D19 或后续同合同。均显式启用，不改变普通 live24。原始数据是历史预制包，整个流程在本地执行。

## 1. 从主机时钟生成价格

```bash
P="$PWD/sf/libexec/servefold"
X="$P/examples/f24"
Y="$PWD/sf/bin/python"
S="$PWD/sf/bin/servefold"
"$Y" -IB "$P/python/capture24.py" "$X/capture.json" prices
cmp "$X/profile.json" prices/profile.json
cp "$X"/{priced,grouped,repeated}.json prices/
```

输入为 capture24/1 的 JSON，包含实际 target、归档摘要 sources、逐笔 traces，使用同一主机的整数纳秒。部分时刻超过 2⁵³，读写时保持整数。样例取自两份已有设备归档的 49 条记录，字段意义见 [组件表](device24.md)。替换为自有同域记录时保持 archive、id 和 role 的唯一性，标注真实目标。不同设备或引擎需要独立标定与验证。

|角色|需保留的边界和量|
|---|---|
|P|prompt 含两个后缀位置，start 至 first 是 P 首次服务，first 至 returned 为尾段，pack_ns 是已有打包计时。packet_bytes 核对包布局|
|remote|sent 至 received 为传输。start、verified、published、registered、first、finish、released 依次决定 D 上各段。loaded 为实际载入的完整位置，outputs 为实际词数。packet_bytes 两端一致|
|local|start、first、finish、released 是本地服务阶段，另有 prompt 与 outputs|

导入产生 target.json、samples.json、profile.json、import.json。最后一份保留输入摘要和逐笔收齐后等待。30 次已有传输累计等待 4917663086 ns，调度时重新产生，禁止并入 D 单价再收一遍。价格与目标文件字节会进入 pricing.json。导入器使用与所附示例一致的 CRLF 换行，保留原件供以后复盘。

## 2. 哪些量能用

```bash
"$S" live24 --config prices/priced.json --out anchored
"$Y" -IB "$P/python/device24.py" prices/profile.json --target prices/target.json --query "$X/query.json"
"$Y" -IB "$P/python/device24.py" prices/profile.json --target prices/target.json --query "$X/outside.json"
"$Y" -IB "$P/python/recommend24.py" prices/samples.json prices/target.json "$X/mixed.json"
```

- 完整 KV 368 位置有 1 条 P 和 15 条远端 D 记录。anchored/pricing.json 将两端分段价组合成隔离估计。首词 464971819、末词 535809490 ns。历史并未在这个在线部署上并走一遍。
- 400 位置取 368 与 544 间插值。remote 的外部链路单列传输 20438073 ns，收齐后总服务 234076348 ns。mixed 中两包 400、528 和本地 192 需要插值，按 [选择性建议](recommend24.md) 先核 ready。
- 560 有 P 记录，D 已超支持宽度，返回 refused。费用链路缺一段时不允许只填其余部分就做自动部署。

### 同一请求怎么选

```bash
"$Y" -IB "$P/python/widths24.py" prices scan --support
cat scan/selection.json
```

这条命令调用同一安装中的 live24 对每种有价宽度各执行两臂。两个独立请求同时到达，不复用页。默认比较 368、448、464、544、560 个完整 KV 位置，两人都要在 900 ms 内收到首词，1100 ms 内结束。可用 --kv 指定宽度，--ttft-ns、--e2e-ns 改双限。输出保留价格副本、每臂配置和回执、首末词与最小余量，qualified 列出所有通过的策略。宽度 560 的 D 无报价，不执行该项。插值宽度 448 的按步首词余量只有 578588 ns，464 则超时。此处达标只表示给定价格时钟下的结果。

--support 另给 variation。固定 P 与准备价，D 采用每次采集的整条记录。插值时以归档名和 id 最后一个斜杠前的部分配对两端。对 X、Y 可各取一条，按两人的接收时序解析求界。示例共 15 条 D 记录，不将 225 种配对视为新实测。448 的按步首词范围为 888.285 至 966.121 ms，只有 52 种配对都过线；464 为 0 种。544 的 6 条 X 出口比 P 慢，Y 反而可在 X 开始解码前申请接收，90 种配对过线。四种宽度按页均在 all_pairs_pass 中。该界仅针对固定 P、双人同到、无共享的前述时钟。

## 3. 同一热前缀的两种在途语义

```bash
"$S" live24 --config prices/grouped.json --out bystep --implementation fast
"$S" live24 --config prices/repeated.json --out bypage --implementation fast
"$Y" -IB "$P/python/ledger24.py" prices/repeated.json bypage
"$Y" -IB "$P/python/boundary24.py" prices/repeated.json prices/samples.json
"$Y" -IB "$P/python/boundary24.py" prices/repeated.json prices/samples.json --warm-ns 119264258 196166075
```

grouped 为默认 wait 加按步接收；repeated 为 repeat 加按页接收。要隔离接收策略，在 repeated 的同目录副本中仅把 d_reservation 改为 step。两人共用 11 页、每人 546 个位置，首词 900 ms、端到端 1100 ms。P 热价按比例缩放是用户选择的假设。若按页在 X 收齐前重发，Y 实际发送 35 页；按步等 X 发布后发 24 页。在途合并只能释放物理占用，不能抵消已经占用的带宽。账单的 already_in_payload_ns 已含于 payload_ns。若对热价只有上述宽范围，先保障双人过线应取按页，不能保证每个时钟下发页都最少。解析条件见 [按步选择](priced24.md)。

已有结果核准须保留实际使用的价格表。即使仅删除 560 的 P 记录，当前 546 提示的计算价和全部配置时钟均可保持相同，但 ledger24 会拒绝拿旧账单去核另一版本。请使用原始文件恢复，或在新目录以新表重新评估。
