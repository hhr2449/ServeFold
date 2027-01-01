# ServeFold 快速上手

## 0.7.0 第一次使用

从 [GitHub Release](https://github.com/hhr2449/ServeFold/releases/tag/v0.7.0) 下载 ServeFold.pyz。在 Linux x86-64 或 WSL 的 Linux 文件系统、Python 3.12+、venv 和兼容的系统运行库下，在新目录运行。详细步骤见[安装与搬移](install31.md)。

~~~bash
python3 -I -B ServeFold.pyz --check
python3 -I -B ServeFold.pyz ./sf
export PATH="$PWD/sf/bin:$PATH"
servefold doctor
servefold example upgrade --out solo.json
servefold audit upgrade solo.json --from 0.30.0 --to 0.31.0 --ttft-ms 7 --out upgrade-report
~~~

打开 `upgrade-report/report.html`。输入只有一名请求，提示词 12 个，长预填上限 4，虚拟每轮 5 ms。0.30.0 的调度规则分三轮，0.31.0 首轮就给满 12 个位置。在 7 ms 时限下，首词由超时变为达标。此命令只需内置 Fast。需要核实与真实控制是否一致时，按[升级说明](upgrade31.md)分别指定两个版本的 CPU 环境，并加 `--verify both`。

用 `servefold example fast --out job.json` 取一份示例，再用 `servefold audit run job.json --backend fast --audit --out result.json` 和 `servefold audit explain result.json --out result.html` 查看请求和缓存。安装后的 `sf/bin/python` 同时提供 servefold 和 sf29 两个 Python 模块。

[工作流与兼容范围](support31.md) · [输入转换](bridge31.md) · [价格变化](history31.md) · [多候选与复核](study24.md) · [联合控制模型](live24.md) · [实验条件](validation31.md)

## 原有服务研究工作流

动态请求图使用 [live24](live24.md)。比较多个部署时，先看[选型与复核](study24.md)和[动态模型的适用范围](support24.md)。若已知逐词输出，需要比较两个引擎版本，运行 `servefold catalog` 查看 `audit` 下的脚本重放命令。下方从 J1 副本池开始，演示如何查到一次改派影响了哪位请求。

ServeFold 在 CPU 上模拟大模型推理服务。给定请求到达、输入输出长度、调度策略和耗时模型，可以逐人查看缓存命中、排队、首词与完成时间。建议先复现一个具体问题，改派一名请求之后，还有哪些人会受影响？

## 离线安装和第一条结论

在[离线发行目录](install31.md)运行。安装需要 Linux x86-64、Python 3.12 以上及 venv、SQLite 3.15 以上，以及兼容的 GNU 运行库。示例无需下载和 GPU。若已安装，跳过安装步骤，将 S 和 P 指向已有安装。

~~~sh
sha256sum -c SHA256SUMS
python3 -I ServeFold.pyz sf
S=$PWD/sf/bin/servefold
P=$PWD/sf/libexec/servefold
"$S" guide23
"$S" experiment --config "$P/examples/experiment23/inflight.json" --out study > result.json
"$S" diagnose23 study --window 1 --off compute --on reuse --request return-first --out why
~~~

先读 study/report.html，开发窗选择 reuse，下一窗只有 2/4 达标。打开 why/report.html，源行 5 的 return-first 留在副本 0，关链与开链时延分别为 6320561 和 6720033 ns。链路上同时有两笔搬运。首词时限是 6450000 ns。原实验另有一次改派，详见 study/w1/impact.csv。固定派发是事后分析。详见[逐人诊断](diagnose23.md)和[版本迁移](public-source.md)。

## 从源码运行旧版双窗示例

使用 Linux x86-64 或 WSL 的 Linux 文件系统。准备 GNU Make、支持 C++20 的 GCC 和 G++、coreutils、Python 3.12 以上和 SQLite 3.15 以上。

```sh
# 在源码根目录运行。research23 包含下方示例需要的 V22 目标。
make -j2 PYTHON=python3 research23
R=examples/research22
./servefold research --config "$R/two-windows.json" \
  --trace "$R/two-windows.csv" --out demo --html demo.html > result.json
```

打开 `demo.html`。两个窗口各有六名请求，要求每窗至少 80% 的人同时满足首词 10 ms、完成 20 ms。每窗需要至少五人同时达标。原门槛下没有跨窗可行配置。复核门槛放宽到 20/30 ms 后，双副本最少负载策略入选。

干预只指定第二窗的 `beta-00` 从副本 0 转到副本 1。后续路由重新计算。打开 `demo/w1/m2/control/alternate-diff/impact.csv` 对照受影响的请求。跨窗口关联记录时使用窗口名和请求 ID。换一组参数时使用新的输出目录。

## 接下来可以做什么

- [重放一次缓存亲和路由](../examples/upstream-studies/vllm-69910/README.md)，观察多复用 640 个 token 为什么反而可能增加排队时间。
- [导入自己的 CSV](transfer22.md)，比较相同配置能否跨窗达标。
- [离线复查服务时限](metrics22.md)，区分逐人联合达标与两项分位数各自达标。
- [部署选择、解码策略与迁移](workflows22.md)介绍更多用法。[上游案例](../examples/upstream-studies/README.md)分别标注模拟、实测与控制逻辑。
- [源码和离线安装说明](public-source.md)列出配套数据和验证边界。旧版手册提到的部分外部数据需自行取得。

默认示例使用合成时钟，不需要 GPU。实机部署前要核对目标设备、批形状、模型和引擎版本。[NOTICE](../NOTICE) 说明样例来源与许可范围。

## 新任务入口

用 `"$S" guide23 --copy my-study` 复制可编辑的 CSV 和配置。导航中的命令已指向当前安装目录。[任务表](tasks23.md) 列出迁移、逐人解释和自己的数据格式。[分组长度输入](../experiments/workflow22/packed23.md) 无需外部数据。[检查旧回放](check_tree23.md) 会区分逐人屏障成立与可以复用原结果。[链路示例](observer23.md) 展示一名不发 KV 的人怎样改变选择。
