# 同一条单请求标定能推出并发决策吗

安装目录为 sf。用设备分段价格合成等单人时钟的三组 live24 输入。只做敏感性实验，没有采集在线运行的时钟。

~~~sh
P="$PWD/sf/libexec/servefold"
X="$P/examples/f24"
python3 -I "$P/python/bridge24.py" "$X/profile.json" "$X/target.json" design
for arm in outlet decoder serial; do
  sf/bin/servefold live24 --config "design/$arm.json" --out "design/$arm"
  cat "design/$arm/logical.csv"
done
~~~

默认 400 个 KV 位置，外加 2 个后缀，输出 4 个词。可加 --tokens 528 或 --method pooled。design/prices.json 列出逐段价格、原包和模拟占页字节数与分摊。SDK 可用 bridge24.project(profile,target,tokens=400,method="staged")。超出 P 与 remote 的共同支撑域返回 refused。device24 对整个在线部署的兼容检查仍拒绝。反复生成时请给新目录。

P 费用只计到首词。连接器还需打包、收齐、校验、发布、注册并重算首词。最后一个动作收费但不再次计入输出数。只取 D 之后的三词作为解码。末词后释放单列。原包 58985568 B，live24 按完整提示占 26 页共 61341696 B。每个配置只限一个宽度。映射保持总纳秒，不据此反推通用带宽。

|处理假设|Y 工具结束 ms|Z 与 W 的派发|双限达标|
|---|---:|---|---:|
|outlet 将固定费用计在可重叠的传输准备阶段|750.454005|Z 在先|4/4|
|decoder 将收齐后的处理摊到 D 三轮|792.002315|Z 在先|4/4|
|serial 用 FIFO 每页服务摊入全部出口费用|847.537690|W 在先|3/4|

三臂的 X 首词均在 192.498673 ms，末词均在 552.955332 ms。Y 和 X 同时到达，Y 末词后工具 5 ms 才解锁 Z。W 在 800 ms 到达。首末双限为 600/800 ms。第三臂 Y 的出口额外等 97.083685 ms。检查 service.csv 的 eligible_ns 和 first_service_ns 可分开准备与排队。三种假设改变瓶颈归属，谁能在物理系统中重叠仍须用两份真实在线请求辨别。

## D 首词与相等轮长

加 --first-token D 会在 P 后执行四轮 D。在 outlet、serial 两个配置中用后三词的平均时长设 D 轮长，从固定处理费用扣除第一轮时长。单人首词与逐段价格至多差 2 ns。decoder 按四轮均摊全部 D 服务，第一轮包含的处理费用不足。400 位置时 X 的末词保持 552955332 ns，首词却提前 104660944 ns。prices.json 的 first_error_ns 按该臂的单人首词减逐段参考首词。比较首词目标必须同时核对这列。

支持单接收槽的 live24 版本还可加 --d-reservation slots。此时 Y 必须等 X 释放唯一接收槽才开始传输，不能用首页表格估算重叠量。可用 [probe24](probe24.md) 的同名参数检查哪些判断还值得实测。

支持按步确认时可用 --d-reservation step。对 400 位置的 outlet，分别加 --y-at-ns 289582370 和 --y-at-ns 289582371 输出到不同目录。两次 Y 工具完成应为 847537702、918411991 ns。为了观察排序翻转，可在这两份 outlet.json 里都把 W 的 floor_ns 设为 880000000 再运行。Z 和 W 会调换次序。
