# 用 ServeFold 做一次工具调用的容量选择

以下命令在包根目录执行，按发行说明选择原生模拟环境和 Fast 可执行文件。三个 JSON 文件内含完整输入，均为合成 token。每个服务步为虚拟 5 ms，所有字段中带 ns 的时间均为整数纳秒。示例的服务时限用于比较调度，不代表某台 GPU 的实测速度。命令输出使用新路径。

## 共享命中和重新准入

```bash
python -m sf29 compare examples/demo.json --out shared.json
```

三个后端共用 5 个可用页，每页 32 词，最多并发 2 个请求，单步预算 128。alpha 先到，beta 晚一步到，两个 63 词提示的前 32 词相同。两人开始时只需 3 个不同页，持续生成后各需 4 页，共享 1 页仍需 7 页。因容量不足，设计上较晚的 beta 会被抢占。

打开 shared.json 的 results.native.rows，查看 beta 的 admission_hits（每次准入的时间和命中数）、preemptions、hit_tokens、cumulative_hit_tokens。分别看首次和重入，不能把多次命中总和直接当成首轮节省的提示长度。checks 下每端的 first 给出首个分歧，partial 表示观测未齐。

## 双亲汇合

```bash
python -m sf29 compare examples/turns.json --out turns-result.json
```

plan 输出查询信息，结束后 5 ms 发起 catalog、10 ms 发起 stock，两者可并行。answer 保留 plan 和两次查询的生成历史。它的 arrival_ns 是 catalog 结束后 10 ms 与 stock 结束后 5 ms 中较晚的时间。输入中非根请求的零是占位。真实提交可能还要等当前服务步结束，submitted_ns 保留该区别。换部署后，每次根据本次父完成重算。

## 选一个满足时限的配置

```bash
python -m sf29 scan examples/scan.json --out choice.json
```

scan.json 内嵌同一份 turns 输入。每个请求从其释放到首词最多 10 ms，整图从第一个根到达至最后完成最多 155 ms。四个候选按下表定义，均有 32 页，使用共享前缀。所有请求满足时限后，依次优先页少、单步预算小、槽位少、整图用时短，最后按声明顺序。这个顺序表达本例的资源偏好。

|候选|单步预算|并发槽|要观察的问题|
|---|---:|---:|---|
|serial|128|1|两次工具调用会不会排队|
|small|64|2|96 词根提示需要分两步|
|balanced|128|2|能否一步提交根提示并让两次调用重叠|
|wide|256|3|继续扩大是否还会改善选择|

查看 nomination、recommendation 和 status。前者为筛选提名，后者只从有原生回执且达标的配置中选取。optimal 和 infeasible 仅在原生覆盖全表时给出，范围限于声明的配置。feasible 只证明一个选择合格，rejected 表示提名被原生否决，unverified 表示没有足够原生信息。candidates 逐项保存 screen、实际取得的 native、comparison 和可选 frozen。检查 comparison.status、first、missing 来判断引擎一致性。筛选结论和原生结论相同仍可能存在逐词差异。没有支持的配置带 unsupported 原因，缺失结果不按零处理。

本例还保留一次沿用旧到达时刻的对照。先执行 small，再把该配置观测到的所有 arrival_ns 固定，移除依赖边，仅用筛选引擎重放其他配置。frozen.changed 比较冻结和闭环是否给出不同提名。candidates.balanced.frozen.release.offsets 中，正值是多等，负值是早发。基准为冻结回放中父完成加边延迟的最大值。frozen_from 自身直接复用原图回执。冻结对照不参与推荐。删除 frozen_from 即可省去这些额外调用。

workflow_ranges 固定逐请求条件，列出整图时限每一段会选择谁。from_ns 包含端点，until_ns 不包含端点，null 上界表示无限。picks 只列覆盖完整的字段，值为 null 表示无解。分界来自已经取得的完成时刻，无须重新回放。此例可以检查是否只因旧时间表多等了一步就漏掉可行项。

## 改成自己的工作负载

将 case 换成完整请求图。choices 是含唯一 name 和 config 差量的数组，可修改 pages、budget、max_seqs 和 apc。slo 支持 ttft_ns、e2e_ns（每请求从实际释放到末词）、workflow_ns，至少填写一个，所有指定约束均需满足。backend 可用 fast、native、page、depth、carry、hybrid。audit 默认 true。verify 默认 all，改成 winner 只复核一个提名，none 仅筛选。直接选 native 时原始结果已经是逐轮原生，无需再执行一遍。

```python
import json
from pathlib import Path
import sf29

spec = json.loads(Path("examples/scan.json").read_text(encoding="utf-8"))
spec.pop("frozen_from")
spec.update(backend="hybrid", verify="winner", audit=False)
result = sf29.scan(spec)
print(result["status"], result["nomination"], result["recommendation"])
```

calls 按实际顺序记录执行调用和墙钟。invocation.opened_session 指示是否另建原生会话。scan 的 wall_ns 从接口进入到完成决策，CLI 的 job_wall_ns 还含文件读写与关闭会话。两者与模拟服务时间分列。

当 page、depth、carry 或 hybrid 的实际 backend 为 pr:native 且 acceleration.effective 为 native 时，这一次筛选已经取得原生结果。scan 在 native_fallbacks 中列出这些候选，原生摘要以 reused_from="screen" 标注来源，保留回退原因。此时不再单独调用原生，不生成同一份回执对自己的 comparison，候选标明 acceleration_verified=false。即使 verify 为 none，已经观测到的原生结果也可用于推荐。请按 calls 统计真实调用次数。冻结对照始终不计入原生证据。

例如把同一份 spec 的两个候选改为如下配置。这里故意先执行声明靠后的关缓存项。两项若达标且资源和工期相同，仍由声明在前的开缓存项获得提名。winner 绑定这个候选的真实筛选回执。若交换声明顺序且仍同分，已回退的关缓存项获得提名，无须再次执行原生。

```python
spec.update(backend="hybrid", verify="winner", frozen_from="off", choices=[
    {"name": "on", "config": {"budget": 256, "apc": True}},
    {"name": "off", "config": {"budget": 256, "apc": False}},
])
```

## 只有 Fast 时如何读报告

安装了 Fast 且缺少指定的 vLLM 源或 CPU 依赖时，默认扫描仍保留 Fast 结果，native_unavailable 解释缺少哪项依赖。只尝试首次原生核验，其余缺同一依赖的调用记 skipped。此时 status 为 unverified，recommendation 为空，nomination 可供后续原生环境复核。普通配置错误、库内部导入错误和执行失败继续上报。已知只用 Fast 可设 verify 为 none。

这份示例的 Fast 观测中，serial、small、balanced、wide 整图分别为 210、160、155、155 ms。首词目标排除 serial，155 ms 时限下提名 balanced。沿用 small 的旧时刻后，balanced 和 wide 的两路调用各多等 5 ms，汇合相对两路完成仍准时，整个 [155,160) ms 区间漏掉可行部署。此结论限于示例输入和虚拟时钟。

## 更长的前缀和接近容量的生成

```python
import json
from pathlib import Path
from sf29.study import pressure

case = pressure(sessions=6, phase_ns=0)
Path("pressure.json").write_text(json.dumps(case), encoding="utf-8")
```

默认每人两个请求。共用 64 页系统提示，每人私有 320 页，初始合计 1984 页，池容量 2048 页。每个根生成 512 词。如六个根同时保留到生成尾部，最多需 2080 页。根结束后 10 ms 回填一页工具结果，继续生成 128 词。调大 phase_ns 使根到达时间错开。生成函数只创建输入，不调用引擎。实际重入、命中和资源差异请看审计回执。
