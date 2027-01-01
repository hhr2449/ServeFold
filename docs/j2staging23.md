# 有界收包与单解码器

在源码根目录执行 `python3 -I -B python/j2_23.py --config examples/j2_23/staging.json --out cycle`。安装版用 `servefold j2 --config FILE --out NEW` 或 `servefold.j2(FILE, NEW)`。保留 ServeFold.j2/1 原生预填充模式。此处的 ServeFold.j2staging/1 从两包已经预制的 KV 开始，计算一次请求的四词响应，另有一个本地未命中任务。每次使用新目录。

## 最小反例

例子以一个阻塞诊断结束。0 在 0 ns 保留 58,985,568 B，29,350,125 ns 收到。2 在 12 ms 已可执行，long 坚持先等 1。150 ms 时 1 到达，需要 77,859,936 B，剩余 18,874,368 B。0 必须先执行才能腾空间。summary.json 给出 staging_cycle、持有人和所缺资源，staging.csv 保留原始动作，wire.csv 记录源到目的实际服务。没有完成时间。

复制输入分别只做下列单项改动。

| 改动 | 执行顺序 | 合格人数 | 退役 ns | 暂存峰值 B |
|---|---|---:|---:|---:|
| admission 改 protect_long | 1,2,0 | 2 | 883051179 | 77859936 |
| capacity_bytes 改 136845504 | 1,2,0 | 2 | 883051179 | 136845504 |
| rule 改 ready | 2,0,1 | 3 | 699693450 | 77859936 |
| capacity_bytes 改 77859935 | packet_exceeds_capacity | — | — | — |

另从原例把 window.lag 改为 [0,0]、window.local_at 改为 235000000、rule 改为 ready。release 保持 published 时 0 发布即交出暂存，1 在 192823696 ns 收到，先于本地 2，三人达标。只改为 released 时 1 延至 317684395 ns 收到，2 先执行，1 的首词及完成升至 644618864 和 716998061 ns，双超时。两者排空同为 717043575 ns。只看末次退役会漏掉反转。

## 合同

* window 按 0 短、1 长、2 本地。lag 两个计划可发时间，local_at 本地可执行时间，均为非负整数 ns。TTFT 与 E2E 分别从这三个时间到 first、finish。两条门限包含相等。score 顺次取不合格人数、三人 E2E 和再加长包 E2E。退役延迟另计到 released。
* rule 为 ready 时每次从已就绪任务按就绪时间再按 ID 选；urgent 在选择时优先已就绪的 1；long 总先等 1。各任务串行占槽到 released。admission 为 arrival 时按到达顺序给整包留位，protect_long 给 1 预留容量直至实际提交。源从提交锁到收齐，暂存从提交到 published 或 released。每刻先结算收包和释放，再准入和选择。暂存仅计有效负载及 3168 B 包头，不含预制源、磁盘或 GPU 工作集。
* private 各自按插值总传输时间独立计，shared 或 fifo 改用一个双向链路。共同价格示例为 `{"mode":"shared","unit_bytes":134486208,"ns_per_unit":72706903,"setup_ns":0}`。每包先付可重叠的 setup_ns。ns_per_unit 为零记 link_down。链路按 D23 Q24 进度，完成向上取整到 ns。同路等权或按提交顺序串行。link_ns 是各链路忙时总和，shared_ns 仅计实际平分带宽的区间，byte_ns 是暂存占用积分。
* clock 为 F 设备栈两次校准按阶段的均值，KV 352–560 每 16 个位置一页，本地 144–224，区间内按长度插值，超出范围拒绝。费用对应 ExampleConnector 预制、单 D 同步执行且独立前缀，收齐后依次校验、写入发布、注册、首词和后续词。有限缓冲、释放点和共享链路属于模拟干预，未在采集机器上施加。输出记录时钟与资源，不生成词内容。
