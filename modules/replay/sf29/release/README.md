# release · vLLM 0.31.0+cpu 与 0.30.0+cpu 参考路径

默认固定 0.31.0+cpu。选择上一版时，在创建新会话前设置 `SF29_RELEASE_VERSION=0.30.0+cpu`，并将 `SF29_RELEASE_PYTHON` 指向装有该轮包的隔离解释器。版本与实际安装不符时拒绝执行。[0.30 的 14 个源码摘要](pins030.json) 独立核验。该版使用 skipped_waiting，回执记 skipped_queue，没有自适应阈值选项。

显式选择 `release` 使用已安装的 CPU 发行轮包。每个会话在隔离子解释器运行，父进程可以同时保有模拟 PR 的环境。默认使用当前解释器，环境变量 `SF29_RELEASE_PYTHON` 可指定另一个带发行轮包的 Python 3.12。子进程只将当前安装包根放在 PYTHONPATH。启动时检查发行元数据、实际导入路径和 [14 个源码摘要](pins.json)。无需 PR 源树。使用离线配置和本地模型描述，无模型权重下载。

~~~python
from sf29 import Runner

with Runner() as app:
    result = app.run(case, "release", audit=True)
    print(result["release_runtime"]["source"])
    print(result["rows"])
    print([s for s in result["steps"] if s["victims"]])
~~~

也可单次调用 `sf29.release.run(case, audit=True)`，或直接复用 `sf29.release.Session()`。在相同配置下保留 LLMEngine 和 EngineCore，重新构造 Scheduler 和空 KV 池，允许更换计费参数。配置变化时重建引擎。每个 case 的时间原点和前缀缓存独立，case 内的请求可共享前缀。

## 策略和回执

- config.prefill_schedule_interval 缺省 1，接收正整数。effective_config 记录发行版实际接收的间距。该版本仅在数据并行引擎中按步节流。本路径固定单实例，普通 EngineCore 每轮都允许预填，顶层 local_prefill_interval 始终为 1。release_runtime.prefill_gate 与 external_prefill_throttle 记录真实入口及其返回值。跨案复用时重建调度器并核查步数、容量标记与页池复位。
- 审计时逐轮核对 Scheduler.schedule 实收的 throttle_prefills，counters.unthrottled_steps 包含零授予轮。该值只表示外部没有节流，预填仍受槽、预算和可用页约束。
- config.policy 缺省 fcfs。选 priority 时请求可传有符号 32 位 priority，值越小越优先。原生堆按优先级与真实入队序取等待者。运行者仍按运行序推进，空间不足时 priority 选优先级数值最大、同值入队最晚的人。queue_keys 按入队顺序记录实际 Request 的 [原 ID, priority, arrival_time]。arrival_time 为从 1 起的唯一序号，释放和提交时间仍取 rows 中的原始纳秒值。
- config.long_prefill_token_threshold 缺省 0。0.31 关闭自适应，轮初运行与等待者总数超过 1 时才应用正阈值。0.30 对单人同样限额。effective_config 来自生效对象，release_runtime 列出实际队列、调度器、阈值配置与源码校验，直接调用无回退，fallback 为 None。
- 审计顶层 withdrawals 仅记录同轮分配成功后被抢占的预订，按撤回次序提供 step、原类型 id、tokens 和 new_blocks。领页后又退回的页仍计入当轮领页总量。发生抢占却没有授予时，保留执行器和输出处理，计入 empty_steps，虚拟时间不前进，linear 形状为 [0,0,0]。external_charges 只计有授予的轮次。

## 模拟边界

- 实际运行发行版前端、EngineCore、同步 FCFS 或 priority 调度器、KV 管理器、前缀命中与输出处理器。设备执行器按真实请求的已产词数读取给定脚本，分块预填未结束时不采样。无真实模型前向、GPU 或设备吞吐测量。
- 单层全注意力 llama-8192，词 ID 在 0 至 8191，页长 32 或 64。可用页数、并发槽、步预算、APC 与完整输入准入开关传给发行版并核对生效值。物理页数另加一张空块。预算不得小于槽数。提示与全部输出合计不超过 min(65536, 可用页数×页长)。支持给定词和无环完成依赖图，子请求按所有父完成加各自延迟的最大值释放，同刻按输入顺序。
- 发行版按外部整数纳秒计时。step 每个工作步收一次步价。linear 按实际授予前已算位置是否小于原提示长度区分预填和解码，每个有授予的轮次收费 base + P×prefill_token_ns + D×decode_token_ns + K×decode_kv_ns。P 为预填授予词数，D 为解码请求数，K 为这些解码请求授予后的已算位置之和。PR 61506 另有上游模拟工作器、设备估时与虚拟时钟，比较时请保留 backend、version 和 clock_rule。
- hit_tokens 取前端最终报告。审计下 admission_hits 记录首次和重入每次获准时刻及此前命中，cumulative_hit_tokens 单列其和。每轮 victims 按实际抢占顺序记录，new_blocks 是新领物理页数，free_after_alloc 与 free_after_finish 分别是调度后、处理输出后的空闲页数。resource_events 保留步中失败申请和受害者释放前后状态，requested 对应当时请求总词数。仅 linear 携带 price_shape。轻量模式省略逐轮与资源事件。
- release_runtime 中的 worker_cpu_ns 为子进程处理本案的 CPU 时间，首案包括导入，不含协议序列化。父进程的 python_process_ns 不包含子解释器。顶层 wall_ns 和 cpu_ns 覆盖本案驱动，init_ns 单列。虚拟完成时间与这些宿主计量分别使用。

源码由 V25 C 的发行版执行器与冷复用、V26 C 的发行版控制驱动迁移。输入图和整数价格口径共享包内原生合同。
