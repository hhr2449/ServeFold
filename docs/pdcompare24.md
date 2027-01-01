# 对照 live24 与 AISim 分池执行

从已安装目录运行单人示例。P 指向安装根的 libexec/servefold，S 指向 bin/servefold。

```sh
"$S" live24 --config "$P/examples/external24/one.json" --out one
python3 -I -B "$P/python/pdcompare24.py" one "$P/examples/external24/aisim-one.json" > paired.json
```

外部例件是 AISim 0.15.0 原生 Rust Replay 在合成单人上的 completed_requests、per_request 两个字段，仅删除随机 UUID。输入为 16 个提示 token，生成 3 个，传输 1 MiB，带宽为十进制 1 GB/s，P、D 每批各 8 ms。核对 requests.a 的下列绝对事件，单位 ns。

|事件|ServeFold 默认|AISim|
|---|---:|---:|
|到达与 P 准入|0|0|
|D 预留|8000000|8000000|
|收齐与 D 准入|9048576|9048576|
|首词|8000000|17048576|
|末词|25048576|33048576|

这里最早的区别出现在 P 完成时。ServeFold 同时产出一个词，AISim 在 D 上执行第一轮才产出。保留差异才能解释后继的就绪时刻。外部没有报告的实发序号不能按数组次序补写。sf.dispatch_id 来自 identity.csv 和 dispatch.csv，aisim.session 来自原生回执。p、d 是实际 worker 编号，-1 表示未经过该阶段。reserve 是预留时刻，不能替代选 D 时刻。

对真实树，第二个路径可直接用 AISim 的原始 JSON 或 gzip。限同一棵 WEKA AgentX 树、无重试或取消、全部完成、每人恰好一次。配置使用 outer:N 或 outer:N:inner:M 原始身份，单人私有请求也可用原生 request_1。工具核对身份、长度、派发归属和各自父边释放的 max 公式。gate_misses 列出外部实际到达相对输入父边的差距。changes 是逐字段的变化 ID，first_changed 取双方到达较早者排序，同刻按 ServeFold 派发序。传输、预留、命中和端到端指标各有口径，gate_misses 非空时应先解决输入语义。外部价格、拓扑和前缀作用域由采集端固定。

源码中的 experiments/external24/agent_pd.py 可从公开 0003.parquet 分别生成 live24 配置与 AISim 原生作业，依赖 AISim 0.15.0 和 PyArrow。--tree 22 --upgrade 会产生 p1d1、p2d1、p1d2 三个目录。ServeFold 使用 least，AISim 使用 round_robin。各自从原始输入推进后继，双方均不消费对方的完成时间。外部工具、原始公开树、设备模型与测试用时不随示例分发。

## 核对真实 P 工作量

对合成开环可使用每条记录一个 request_N 的外部轨迹，严格按同一发送顺序输入。对真实树始终使用原始树身份。比较支持全量 grants.csv。ServeFold 的 p_reuse 取第一笔 P 的 past，p_work 取该请求后续所有 P 计算 token 之和（含第一笔），逐笔核前后位置并核总和等于提示长度。pd_pages 与 pd_bytes 取 D 预留的实际传页，排除额外写回。新版本有 source.csv 时另核源解锁。AISim 的 p_reuse 取 prefill 准入历史，按原输入减去它计算 p_work。

reserve_to_ready 是预留到收齐的时间。存在共享、占槽、目的激活延后时，这段时间不能直接换算传输字节。source_released 是源解锁，可能晚于目的激活。检查设备归属时先区分显式指定 decoder 及 override 和实时 least。若想对齐首词在 D 的部署，在模板中增加 first_token 为 D。对齐 P 复用还需支持该功能的版本并设置 prefill_cache 为 true。

## 三父终结传递的分歧

```sh
"$S" live24 --config "$P/examples/external24/four.json" --out four
python3 -I -B "$P/python/pdcompare24.py" four "$P/examples/external24/aisim-four.json" > joint.json
```

四人合成树在 outer:0 结束后同时释放两名子请求。outer:3 等待原根结束再加 20 ms 和两名子请求各自完成。外部原生 AgentX 回执只留请求与完成数，逐人删去 UUID，agentic 只保留 request_id。以 1P1D、D 首词、P 缓存及默认预留方式运行，两个子请求的 P 各复用 4160 个 token。ServeFold 的第二个子请求在 D 忙时先收齐；AISim 等第一个子请求结束后才预留。传输 4 页需要 65536 ns，外部的三父汇合随之晚 65536 ns。基准排空分别为 132390912 和 132456448 ns。

## 接收规则会改变最少实例数吗

安装版包含 d_reservation=slots 后可运行以下独立入口。

```sh
python3 -I -B "$P/python/pdchoice24.py" "$P/examples/external24/menu" choice
```

每人都须在 42.5 ms 内收到首词并在 60 ms 内完成。每个 P 或 D 工作者单价相同，限定 1P1D、1P2D 和 2P1D。第一个提示 48 个 token，输出 4 个。第二人 25 ms 到达，输入 49 个，前 48 个完全相同，输出 2 个。开启 P 实体缓存和 D 首词。程序先校验合成例件摘要，然后用安装版逐格执行 pages 和 slots，逐人配对已采集的 AISim 0.15.0 原生结果，拒绝派发不一致。支持 D 接收步边界的版本可加 --step。

1P1D 的第二人只需计算 1 个 token。按页预留时可以提前传输，第二人首词延迟为 42.145728 ms。等 D 槽时要到第一个人结束才传，延迟为 43.194304 ms。pages 选 1P1D 共 2 台，slots 与 AISim 选 1P2D 共 3 台。两个邻近门限 42 与 43.2 ms 是对同一批事件再计分，分别同选 3 和 2 台。choice.json 列出所有可行候选、平局及最少实例，*.pair.json 可追溯同人的首差。AISim 记录是自行生成的两人输入的实际回执，保留 completed_requests、per_request，仅去掉随机 UUID。枚举和选型由本工具统一完成，等价实例数不折算 GPU 数或费用。

## 区分第一条不同的请求和最早分歧的时间

同一命令也支持 observability=compact。完整档从 P 的 grants 恢复已命中量和实算量，精简档用 prefill 与 work 按派发号交叉核对。仅接受每人一个成功尝试。first_changed 按到达顺序列出各字段最早受影响的请求。earliest_event 在两份结果都有定义的绝对时间列中找最早变化，列值 -1 表示未发生，取另一侧真正发生的时刻。此项不会把 TTFT、命中数或派发编号当作时刻。若只差非时间字段，该项为空，需同时查看 changes。

## 用两个请求看三种配置如何改变选择

支持 observability=requests 和 key_pages 的安装版可直接用随包合成原件。P 指安装根下 libexec/servefold。该脚本按当前图和配置实际执行九个候选。离线对手为 AISim 0.15.0 原生 Replay 的逐人结果、人数及 play 终态，已去除随机 UUID。用户可从同包 delivery_example.py 的 --capture 入口自行采集。全程无需下载原始公开数据。

```sh
python3 -I -B "$P/experiments/external24/delivery_example.py" "$P/examples/external24/delivery" --libexec "$P" --out small
```

同一双轮会话先生成 2 个词，结束 2 ms 后第二轮扩展 64 token、再生成 4 个词。首轮长度为 x，P 每步上限为 q，传输每页花 w ns。D 出首词，P 与 D 计算每步各 8 ms，P 开缓存，D 只补缺页。第二轮的 P 实算 64，故两人排空时间为 (ceil(x/q)+7) × 8000000 + 2000000 + (x+64)/16 × w ns。每格两人都通过 128 ms 首词和 8192 ms 完成限制，按更早排空选择。表中时间为 ms。

|首轮 token|link 3072 与 8192 ns|balanced 6144 与 16384 ns|chunk 12288 与 32768 ns|选择|
|---:|---:|---:|---:|---|
|3072|67.605632|69.211264|72.422528|link|
|3136|75.638400|69.276800|72.553600|balanced|
|6208|85.211264|80.422528|78.845056|chunk|

在 3072 后增加一个来源块，link 需要多算一轮，第二列原来的传输优势随之消失。再越过 6144，chunk 的额外传输小于节省的一轮 P 计算。示例把预算和链路作为成对的部署设置，没有按实时成本或硬件报价排序。

pdcompare24 对 requests 档按 attempts.id 和 dispatch_id 分别核图中行号与 logical 终态，要求首次尝试即成功且人数完整。P 实算取 p_tokens，复用量为 16 乘以 reused_pages 与 batch_pages 之和。预留、激活、D 准入和源释放分别取 reserve_ns、ready_ns、decode_ns、unlock_ns。有未完成或重试的任务请保留原生账本，跨工具公共口径只覆盖每人一次成功。

## 同键在途中，最少实例会改变

本例要求 C23+D19 或更新的安装包，i14 未提供新的在途开关。原有 wait 仍为缺省。两组都是 1P1D 与 1P2D 之间选最少工作者，要求两人都在首词 37 ms、总时长 50 ms 内完成。两组均显式关闭主机页，不改变输入与价格。每个空目录独立运行一次。

```sh
I="$P/examples/external24/inflight"
for policy in wait repeat
do
  "$S" batch24 --config "$I/$policy.json" --out "$policy" --implementation fast
  "$S" study24 pick "$policy" --percent 100 --out "$policy.pick.json"
  for arm in p1d1 p1d2
  do
    python3 -I -B "$P/python/pdcompare24.py" "$policy/arms/$arm" "$I/$arm.json" > "$policy.$arm.pair.json"
  done
done
"$S" study24 replay repeat --selection repeat.pick.json --out repeat-audit
```

第二人在 9 ms 到达，17 ms 完成 P。两人的头两页相同。第一人的三页此刻还在传。wait 会等到 20.582912 ms 才预留第二人，届时只用传一页。repeat 只认已发布前缀，在 17 ms 就可预留，三页独立付费。此时 1P1D 中第二人的首词延迟从 35.582912 ms 增至 39.165824 ms。增加一个 D 可让两人同时执行。37 ms 用于显示这组已知观测的决策翻转。外部文件仅保留 AISim 原生 completed_requests 与 per_request，移除随机 UUID。比较时同时检查终态、人数、派发、时钟及选型，不能只比排空。
