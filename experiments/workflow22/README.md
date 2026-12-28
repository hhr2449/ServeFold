# 用同一命令比较公开工作负载的副本池

在 Linux 或 WSL 上使用 Python 3.11。Qwen B、Ouro 只需标准库，WEKA、POLARIS 还需已有的 PyArrow 25。以下命令使用安装目录 SF，读取本地副本。输出必须是新目录。安装程序与读取器各安装一次。

```bash
tool="$SF/libexec/servefold/experiments/workflow22/workflow.py"
python3 -I -B "$tool" qwen qwen_traceB_blksz_16.jsonl result --start 132096 --count 2048 \
  --slo 250 5000 --cell 2,least,32768,24,768 --cell 3,kv,32768,24,768
```

每个 cell 依次为副本数、策略、每机可用页数、最大批量和每轮位置预算。least 取未完成数最小者，kv 优先可见完整页命中再比队长，rr 按派发轮次循环。位置时钟、每页 16 个位置，按授予接纳，反馈无延迟。策略只见已到提示及派发时状态。每次运行从原始字节校验开始，一次解析装配，多次独立运行。只给一个 cell 就是单问。可重复传入 --expected 指定各源文件的 SHA256。--private 去掉所有共享标签，用于核共享贡献。

|格式|本地输入与窗口|附加选项|
|---|---|---|
|qwen|B 的原始 JSONL，起点为行号，timestamp 单位秒，窗口首人归零，仅提示完整页|--speed 3 把到达间隔缩至三分之一|
|weka|AgentX 单个 Parquet，起点为物理行号，连续完整会话。64 位置块限定在会话、模型和流的共享作用域。每个会话起点归零。|--speed 20 同时压缩根间隔和推断等待；子请求始终等待实际完成|
|ouro|包含 rank0 至 rank7 的目录，各文件从 JSONL 开头给出，按组号取连续组，每组 8 个完整样本|--step 2 --lanes 8|
|polaris|单个 step Parquet，按物理顺序每 16 个连续同 uid 的样本组成一组|--lanes 8|

起点从零开始。两类成组任务以组序号轮转分配 lane，首组从零开始，后组等待所在 lane 前一整组的实际完成。lane、WEKA 推断的跨流屏障和等待均为实验设定。WEKA 缺少可表示的绝对下界、任一调用超出 262144、Ouro 缺样本等会报告错误，保留原窗口。请勿使用 Python -O，WEKA 上游转换器有断言。

`decision.json` 的 selected 是从零开始的候选下标或 null。每个请求按实际发送计算首词和末词时延，二者都满足 --slo 的毫秒门槛才通过。--percent 默认 95。合格者按机纳秒、末词 p90、输入顺序选最小。机纳秒是副本数乘从零到排空的时间。reference 给出按人数优先的排序首项，不覆盖拒绝。joint_first_ns 是保持两门槛比例时，满足联合比例的最小首词纳秒数。下降 1 ns 即不合格。boundary_ids 指边界上的请求，versus_first 给出相对第一项失去和挽回的身份。complete_groups 按同组全员通过计算。group_finish90 是组结束绝对时刻。

从 ids.csv 对照原始身份，interaction.txt 的第一行后是父、子和延迟纳秒。候选 c0、c1 等各保留完整请求与派发表及跨工具统一的 common.csv。timing.json 给出实现摘要和准备、执行、评分三段纳秒；正式全程计量还包括外层启动和退出。外部对照才需 --external 指向独立 Go 客户端，BLIS 提供原生 vLLM 授予、更新和 KV，客户负责图、多机策略及位置钟。
