# 按实例生命周期重算路由

```sh
make bin/servefold-cluster
python3 -B tests/elastic20.py /tmp/elastic-example
cd /tmp/elastic-example
# 把 SF 设为构建出的 servefold-cluster 绝对路径
cp scale/life plan
printf '1 3 4 64 32 0 4 64 32 0 4 64 32 0\n' |
  "$SF" test.kvt 1 1 stages 5 elastic20 0 0 plan requests.csv \
  --online20 builtin decisions.csv - events.csv
```

每个网格实例表示一次独立的实例生命周期。资源规格和计划的行序一一对应。计划按创建时间非降序，一行四个整数 `slot create_ns ready_ns stop_ns`，以下为上例。

```text
0 0 5000000 22000000
1 10000000 12000000 32000000
0 35000000 40000000 -1
```

slot 是物理位置。其余三项为创建、就绪、停止新准入的时刻，-1 持续提供服务。就绪时刻包含、停止时刻不包含。实例收到请求后负责完成，即使本地队列还未获得首轮授予。缩容只禁止新路由。最后一个已分配请求退场和停止准入均发生才可再次使用该位置。旧前缀失效，位置复用分配新的独立调度器及页池。模拟保留各次生命周期的内存和指标至汇总，未对退役对象做内存压缩。

路由仅支持内置 0、2、5，分别为按全局派发序号对可用实例数取模、最少未完和 KV 亲和。按当前可接单的生命周期行号排序。即时反馈，单格，外部到达，位置、stages 或二进制费用表。若没有就绪实例，在前端按输入顺序等待到下一次就绪。后续没有任何服务、强制选择未就绪或已退场实例、同槽尚未排空即重启都会报错。干预 `id:instance` 指定生命周期行号。

- requests.csv 的 send 是原始到达，TTFT 和 E2E 含前端等待。decisions.csv 的 send_ns 与 events.csv 的 dispatch 为实际派发。两时刻之差是等待可服务实例的时间。
- plan.events.csv 记录时间、同刻序号、事件、生命周期编号和物理位置。事件先后为 stop、drained、create、ready。与请求事件合读时，同刻先处理已运行批次的完成，再应用生命周期变化，然后派发，最后启动新批。
- 结果中的 instances 是生命周期个数，finish_ns 是最后推理输出，scale_end_ns 是推理和计划事件全部结束时刻。没有物理热迁移或开机操作，冷启动持续时间使用计划输入。

手算例的 ID 1 于 16 ms 在旧 0 命中 16 token，22 ms 停止新准入，31 ms 旧 0 排空。ID 4 于 33 ms 到达，40 ms 在新 2 获得服务，首次未命中。ID 5 复用新缓存。ID 3 归 1，32 ms 停止准入后仍运行至 41 ms。
