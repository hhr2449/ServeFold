# 解释一次 J1 传输开关

在新目录用已安装的 ServeFold，令 P 指向安装目录内的 libexec/servefold。

~~~sh
servefold explain23 "$P/examples/explain23/study.json" study
~~~

SDK 调用 `servefold.explain23(config_path, output_directory)`，输出目录必须是新的。研究输入为一个 J1 位置时钟方案，带正的 transfer.ns_per_page 和同一人的 slo.ttft_ns、slo.e2e_ns、slo.required_percent。沿用 J1 的相对路径、CSV 或 APC KVT1、2 至 4 同构副本、原生 rr、least、kv、缓存与传输规则。关闭链路的唯一参数改动是将 ns_per_page 置零。拒绝外部落点、提前安排的取消、单点改派、步钟、加速模式和被打包器跳过的源行。

## 如何读四格

前两次自然运行只看当时公开的队列和已发布前缀。随后仅在进程内部固定每个请求的落点，重新计算整个队列、页分配、抢占、传输、发布、命中与完成时刻。后验落点包含另一条轨迹上的决策信息，不能作为在线策略。程序不接受外部固定落点，不给部署候选。四格都保留 J1 的逐人、事件、资源数据，后验格的 decisions.csv 用 posthoc_fixed 标注并留空策略建议。

|符号|目录|使用的落点|链路|
|---|---|---|---|
|A|off|自然关闭|关|
|B|posthoc_off_routes_on_link|固定 A|开|
|C|posthoc_on_routes_off_link|固定 D|关|
|D|on|自然开启|开|

explanation.json 的 effects 对每个量均采用后项减前项。good 正数代表多人达标，延迟正数代表变慢。以 A 为起点，先开传输的路径为 direct_old = B−A、feedback_on = D−B。先改变落点的路径为 feedback_off = C−A、direct_new = D−C。两条路径都加到 total = D−A。反向从 D 出发时同一边取负。interaction = D−C−B+A 表示落点改变对传输效果的影响，已包含在两条路径的各自和中。固定落点的效应仍含传输引发的队列、缓存和重算变化。两种分解依赖给定轨迹，不把交互强分给某一方。

people.csv 按物理行号从 0 对齐。fixed_off_on 指 B，fixed_on_off 指 C。flips 给每一条边恢复和新增超时的请求编号。请求必须同时满足两项时限。发生容量失败等不完整执行时，分母保留、失败者不合格、effects 与 flips 置空，结果为 incomplete_no_decomposition。即使反事实格过线，也永远不能被选作部署。

## 五个请求的反证

门槛为 5 人中 3 人首词 13 ms 内且完成 100 ms 内。A、B、C、D 达标分别为 2、3、1、2。16 ms 到达的 reader 转移 16 页，首词从 15.313153 降到 7.140257 ms。25 ms 时 long 和 short 两个同刻请求调换实例，short 的首词从 11.993306 增到 57.800559 ms。传输直接恢复一人，改路又损失一人。只有后验 B 格跨过门槛。两条可执行的自然策略都未达标。
