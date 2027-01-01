# 实测价格的适用范围

使用同一价格表联合选择在途策略和 D 排序，见 [四臂选择与复核](order24.md)。

若手里是主机事件的原始时间戳，参见 [从采集记录生成表并核准窗口](capture24.md)。已有分段耗时表时可直接使用下方命令。

安装后 P 指向 libexec/servefold。用全新文件名。工具只用 Python 标准库，直接执行不需要 GPU。

~~~sh
X="$P/examples/f24"
python3 -I "$P/python/device24.py" "$X/samples.json" --fit prices.json
python3 -I "$P/python/device24.py" prices.json --target "$X/target.json" --query "$X/query.json"
python3 -I "$P/python/device24.py" prices.json --target "$X/target.json" --live "$P/examples/live24/parents.json"
~~~

第一条把真实观测按角色和宽度分桶，逐段取中位，同时生成去掉宽度的 pooled 对照。第二条给出 400 位置的远端交付报价。传输由外部链路负责，另列孤立实测传输参考值 20438073 ns，D 收齐后服务只计 234076348 ns。若改为 wire=profile，独立串行总价为 254514421 ns。等待和链路争用均由调用方的调度引擎负责。

第三条只做兼容性判断。live24 默认从 P 发出首词，显式 first_token=D 时与历史传输实验的 D 首词一致。工具还核对槽数、页大小、批宽、容量、执行方式和提示长度。预制包只含完整 KV 页与文件头，live24 的整提示页布局仍不同。预制样本不能给整条在线工作流定价。refused 表示该证据不能用于该判断，原本的模拟参数仍可独立使用。

## 换数据

按 samples.json 填写相同的运行环境及本机分段测量。sources 将每个来源名映射到原始归档 SHA-256，archive 和 id 指向当次采集与请求，不能为同一角色重计。训练文件的内容摘要和价格表摘要分别保存。环境声明需由使用者据实际采集提供，脚本不能证明声明本身属实。当前支持 vLLM 0.31.0、Qwen3-8B BF16、同机两张指定 4090 分别承担一个 TP1 工作进程、单 D 串行。卡序、TP/PP、精度、模型配置或任一已列参数不合即拒绝。

|role|tokens|ns 的字段|
|---|---|---|
|P|可传的完整 KV 位置，提示另有 2 个位置|prefill 为 P 调用至首词，tail 至 P 返回，pack 为打包|
|remote|已完成的 KV 位置，16 的倍数|transfer 为起发至收齐，verify、publish、register、first、decode、release 按 D 服务的相邻时间点计|
|local|本地完整提示位置|first 到首词，decode 从首词到第四词，release 为尾段|

query 中 tokens 是单次查询的宽度，method 默认 staged，可改为 pooled，wire 默认 profile。超范围、未对齐或未知角色均不报价。样例来自 V23 j2dev01 与 j2cal01 的预制阶段。P 每个宽度只有一次预制测量，352 的首轮冷调用已按旧记录排除。P 价格含连接器写出，不含初始化、排队、在线重置和 D。remote 有两个宽度各 15 条，local 有 160 的 15 条和 224 的 1 条。不能把拆出的 P 时长与旧窗口的 D 计时当成同一在线运行。
