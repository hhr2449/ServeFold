# 样本能支持多宽的价格区间

在安装目录外，令 P 指向 libexec/servefold。使用与 device24 相同的输入，不需要新采集。

~~~sh
X="$P/examples/f24"
python3 -I "$P/python/range24.py" "$X/samples.json" "$X/target.json" "$X/query.json"
~~~

也可调用 range24.support(samples,target,query)。status 为 refused 时该身份、角色或宽度不适用。insufficient 表示参与定价的宽度中至少一个只有单行，仍返回单点报价，不估计范围。其余为 empirical。示例的 remote 分别在 368 和 544 个完整 KV 位置各有 15 条，P 三档各一条，local 的 224 档一条。pooled 忽略宽度合并前仍检查每档样本量。

每次调用先按角色求完整耗时，再在各宽度取上下界，以线性插值向外取整。to_first 从服务开始到首词，to_last 和 to_release 到末词和释放。P 另列 to_packet 到打包完成。wire=external 时费用由收齐后实际开始处理算，不包含传输或等待。wire=profile 把单独传输纳入累计。累计区间直接用同一调用的合计，避免把不同调用的最坏情况相加。

400 位置外置链路的 D 首词区间 159807482–202864292 ns，历史留出 15 次有 2 次超出，其中一例多 51.285 ms。528 位置区间 199402966–222638942 ns，15 次均在范围内。384 位置另一时段的三次里有一次超上界 103.129 ms。它们是样本支持范围，无法据此给出保证概率、在线耗时或可上线的判断。
