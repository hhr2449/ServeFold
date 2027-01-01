# 让上一步真实完成触发下一步请求

## 一次看完真实改派和错误冻结

从安装目录外执行。S 和 P 均为绝对路径。

```sh
S=/absolute/path/to/sf/bin/servefold
P=/absolute/path/to/sf/libexec/servefold
"$S" j1 --config "$P/examples/j1_23/parents/compare.json" --out study
```

在自然策略配置加 `"compare_arrivals":true` 和一次 override。它打包一次树，再用同一 J1 执行器生成 base、live、frozen 三个普通输出目录和三个可复用的配置。只在三臂能全员完成且无取消时使用，失败或取消场景请按下节单臂运行。输出保留 input.kvt，按原树重新计算每行最早到达，不读取引擎内部的依赖计数。summary.json 列出首个分歧、到达或路由变化的 id、链路竞争峰值、排空和冻结错误。若指定的落点就是原选择，首差应为空。

八人样例的第 19 个事件（从 0 起）把 3 号从副本 0 改派到 1。同为两笔转移，峰值从并发 2 笔降至 1 笔。4 号和 5 号分别提前 3.9、1.9 毫秒。5 未改派，是传输不再重叠的受益者。6 的到达被父任务推迟 3.921992 毫秒。7 的关键父从 5 变成 6。闭环排空晚 892178 ns，冻结后继却显示没有变化。比较绝对完成和到达后服务耗时，可以分清是谁真的变慢。

propagation.csv 每行一请求，既包括干预的后代，也包括只有资源竞争关系的请求。arrival_delta_ns、service_delta_ns、finish_delta_ns 均为 live 减 base，前两者之和等于第三者。服务耗时包括实际到达后的等待、搬运和计算。frozen_error_ns 为 frozen 减 live 的绝对完成差。frozen_barrier_error_ns 为固定到达减去冻结臂自身的实际依赖屏障，负数表示提前派发。

## 分别运行各臂

一批会话在同一个 J1 进程里共享页面、队列和链路。工具耗时按父子边指定。示例用相同的两副本、保底时刻、请求身份和价格。先运行自然派发，再只把请求 2 改到副本 1，最后固定基准到达、保留相同改派，看看冻结后继会得出怎样的错误结论。以下命令从可写空目录开始。

```sh
S=/absolute/path/to/sf/bin/servefold
P=/absolute/path/to/sf/libexec/servefold
cp -r "$P/examples/j1_23/parents" sample
cd sample
for x in base live frozen
do
  "$S" j1 --config "$x.json" --out "$x"
done
```

|观测项|自然派发 base|改派并重算 live|错误固定基准 frozen|
|---|---:|---:|---:|
|2 号完成 ns|11360578|13782570|13782570|
|3 号到达 ns|11460578|13882570|11460578|
|3、4、5 的实际副本|0、1、0|1、0、0|0、0、1|
|5 号到达 ns|18040033|19122603|18040033|
|排空 ns|23080066|24162636|23080066|

在 live/transfers.csv 中，2 等待副本 1 空闲，接收来自 0 的一页。3 多等 100000 ns，排在原本更晚到的 4 后面。5 的最早时刻是 15000000 ns、3 完成加 200000 ns、4 完成三者的最大值。控制它的父请求从 4 变为 3。改派后全窗排空晚 1082570 ns。若冻结后继，3 与 5 各早发 2421992、4141003 ns，导致排空差异消失。只能用 base 和 live 评价干预。frozen 是诊断对照。

## 输入与身份

继续使用 `servefold j1` 和 `servefold.j1(config,out)`。默认外生输入仍按原接口处理。对动态树指定 `"arrivals":"parents"`，trace 为启用 APC 的原生 KVT1 树，或其可读的 .txt 前身。可用 `"$P/bin/servefold" --pack tree.txt tree.kvt 1` 预先打包。每个非空行以空格分隔

```text
tree floor_ns prompt output parent_count [parent_id delay_ns]... label_count [page_id]...
```

- 稳定请求 id 从 0 按物理行计，父在前、同树，边延迟和保底时刻均为非负整数纳秒。树号从 0 连续引入。可混合无父的有序外生记录，树号用 -1。一次输入至少含一个树节点。保留生成段的页标识只适用于输出已固定的轨迹。前缀键按从根路径匹配，单页 16 位置，标签数不超过 floor((prompt+output−1)/16)。
- 所有树在同一次调用中共享冷启动的资源，不额外限制同时在途的树数。根依各自保底时刻到达。每个后继取自身保底与每个父成功完成加边延迟的最大值。多个父同刻取最小物理 id 作为解释。保底严格较晚时 critical_parent 为 -1。发布和完成处理后，同刻就绪者按物理 id 派发，再调度计算。id 不要求按实际到达递增。不得从中间切窗留下缺失父。新进程重新冷起。
- 单次改派仍用 `"override":{"id":2,"instance":1}`。若请求未实际派发，该改派无效并报错。可在 parents 模式配置 cancel_ns，按窗口绝对时刻且不早于自身保底。取消先于同刻完成的成功发布。已经发出的计算在本批返回后终止。祖先失败或取消时，其未派发后代为 blocked_parent，独立分支继续。取消尚未到达者本身为 cancelled。没有实际到达的请求以 arrival_ns、dispatch_ns 为 -1 写出，不能作为成功计时。
- 对照另设 `"arrivals":"frozen","frozen_from":"base"`。基准目录相对配置文件定位，读取其中 identity.json 和 arrivals.csv。必须同一规范输入、运行程序、除改派和路径外相同的显式配置、所有请求完成、到达表摘要一致。只锁到达，仍重新调度、搬运和计算。在冻结中报告 required_ns 由该次实际父完成事后推导，早到量取其超过冻结到达时刻的部分。若早到为零，还可通过 arrival_ns−required_ns 检查过晚固定。
- 使用 position、cache=native，支持 rr、least、kv、共享迁移或 FIFO、当前批估价，可选 advance23=buffer。关闭 feedback_ns、span、单点再报价。frozen 不带取消。多窗 experiment、阈值搜索和设备计时均不接树输入。
- 对纯提示标签、无取消且无迁移的任务，可用 batch_alias=true 允许本批依赖。它只改变同一副本同一批的准入与计算，授予的页到返回后才对外发布。父触发和同刻派发次序不变。默认关闭。

## 读证据

arrivals.csv 记录树、外生保底、实际到达、关键父、边时延、实际状态、按该臂真实父完成算出的屏障、提前量和失败父。未触发时屏障和提前量记 -1。events.csv 的 parent_done 表示这一父端条件已结算，id 是后继、cause 是父、amount 是父完成加本边延迟。arrival、frozen_arrival 后是真实 dispatch。views 和 decisions 按实际派发顺序，requests 按稳定 id。ttft_ns 是相对实际到达的首词延迟；要评价会话总耗时，应比较终点绝对完成时刻与共同会话起点之差。
