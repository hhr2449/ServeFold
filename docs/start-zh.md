# ServeFold 快速上手

## V29 原生回放与跨引擎核对

在 Linux 或 WSL 上从 Git 源码运行时，先进入独立模块并构建 Fast。需要 Python 3.12、支持 C++20 的 G++ 和 Bash。下面的命令仅使用合成示例。

```bash
cd modules/replay
bash sf29/fast/build.sh
./servefold run examples/demo.json --backend fast --audit --out out/fast.json
./servefold explain out/fast.json --out out/fast.html
```

原生控制还需要[指定的 vLLM CPU 环境](../modules/replay/ENVIRONMENT.md)。详见[回放指南](../modules/replay/README.md)与[版本对应关系](replay-v29.md)。Git 源码不含预编译程序和分发包清单。以下 V22 命令从仓库根目录使用。

## V22 路由与容量规划

ServeFold 在 CPU 上模拟大模型推理服务。给定请求到达、输入输出长度、调度策略和耗时模型，可以逐人查看缓存命中、排队、首词与完成时间。建议先复现一个具体问题，改派一名请求之后，还有哪些人会受影响？

## 从源码运行

使用 Linux x86-64 或 WSL Ubuntu 的 Linux 文件系统。准备 Git、GNU Make、支持 C++20 的 GCC 和 G++、coreutils、Python 3.10 以上和 SQLite 3.15 以上。集成环境使用 GCC 13。

```sh
git clone https://github.com/hhr2449/ServeFold.git
cd ServeFold
make -j2 PYTHON=python3 research22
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
