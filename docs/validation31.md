# Release checks / 发布核查

From a Linux x86-64 checkout with Python 3.12, Bash, GNU coreutils and a C++20 compiler, run the same command as [CI](../.github/workflows/validation.yml).

```bash
python3 tests/v31/check.py --build
```

This builds Fast into a new directory, then runs the public `servefold audit` command on the bundled [shared-prefix demo](../modules/replay/examples/demo.json) and [small scheduler cases](../tests/v31/scenarios.py). It prints the receipt directory and the Fast target and binary digest. The default job needs no model, GPU, network downloads during the check, or vLLM installation. The default suite checks 12 successful Fast receipts and one expected input rejection. It covers P32, P64 and four scheduler targets. Use `--against` with one of the four targets below for a separate, single-demo comparison against a real reference. A missing reference fails that check.

## 选择要核查的软件

从源码根运行 [check.py](../tests/v31/check.py)。若省略 `--out`，工具在系统临时目录创建新的结果目录并打印路径。给定目录须尚不存在。命令从结果目录启动，避免依赖当前目录恰好在源码树内。

| 场景 | 命令 |
| --- | --- |
| 源码构建并使用新产物 | `python3 tests/v31/check.py --build --out out/check-source` |
| 核查已经安装的命令 | `python3 tests/v31/check.py --root "$PREFIX" --out out/check-install` |
| 核查另一份完整源码树及其已编译产物 | `python3 tests/v31/check.py --root "$TREE"` |
| 使用单独构建的同版 Fast | `python3 tests/v31/check.py --fast "$BIN/fast29"` |

`--root` 默认为脚本所在的源码树。安装前缀模式调用 `$PREFIX/bin/servefold`，从 `$PREFIX/libexec/servefold` 读取示例。核查随包二进制时省略 `--build` 和 `--fast`。检查器清除继承的 `SF29_FAST`，防止误用其他安装的程序。默认离线核查需要同目录的 `fast29` 和 `fast29-p64`。构建模式用现有脚本生成这两份程序。若只持有安装目录，可以运行 `python3 "$PREFIX/libexec/servefold/tests/v31/check.py" --root "$PREFIX"`。

## 默认核查的判据

[定向用例](../tests/v31/scenarios.py) 只生成小型合成请求。每步 5 ms，无模型推理。目标版本表示 Fast 选择的调度语义。用不同目标得到预期差异，可验证版本选择逻辑，独立原生核对见下节。

| 机制 | 关键观察 |
| --- | --- |
| 单人预填阈值 | 阈值 1、提示 2 词。0.30.0 分两轮，0.31.0 一轮完成。P64 同时有两人时仍各限 1 词 |
| 优先级与平局 | 低数值先运行。同优先级保持入队顺序。整数 2 和字符串 "2" 必须区分。FCFS 携带非零优先级须以 2 退出并报告对应错误 |
| 撤回本轮授予 | 3 页压力下 priority 撤回 A 的 1 词，实际取两页，仅交付 B。FCFS 逐出 B，交付 A，无撤授 |
| 合法空轮 | 2 页时 A 自逐出，授予为空，开始和结束都是 10 ms |
| 预填间距 | 间距 4 时，后到者 H 的首词在 e14cdc39 为 10 ms，在 a772dcc2 为 25 ms。改为间距 1 或仅余 1 词，H 在 10 ms 得到首词 |

核查失败时，命令返回非零并指出失败项。保留结果目录中的 `*.input.json` 与同名输出，便于单独复现。预期拒绝的错误文本写入 `invalid-fcfs.stderr`。例如，从被核查的软件根目录复现撤授，给 `CHECK` 指定结果目录的绝对路径。

```bash
SF29_FAST="$CHECK/bin/fast29" ./servefold audit run "$CHECK/revoke.input.json" \
  --backend fast --audit --fast-target a772dcc2 --out "$CHECK/revoke-replay.json"
```

上例使用 `--build` 生成的程序。若检查随包程序，去掉 `SF29_FAST` 赋值。

## 需要原生对照时

按 [CPU 环境说明](../modules/replay/ENVIRONMENT.md) 准备对应的源码修订或轮包。用绝对路径设置解释器和源码路径。下面的命令假定 Fast 已构建，也可添加 `--build` 或 `--fast`。一次只选一个目标。

```bash
# 同步模拟 PR，按实际源码选择 a772dcc2 或 e14cdc39
SF29_PYTHON="$PR_ENV/bin/python" SF29_VLLM_SRC="$PR_SRC" \
  python3 tests/v31/check.py --against a772dcc2

# 发行轮包，按实际环境选择 0.31.0 或 0.30.0
SF29_RELEASE_PYTHON="$WHEEL_ENV/bin/python" \
  python3 tests/v31/check.py --against 0.31.0
```

`--against` 仅对共享前缀示例调用 `audit compare`，将指定目标的逐轮原生记录与同目标 Fast 的完整审计记录比较。PR 检查实际提交，轮包检查完整的 `+cpu` 版本。若参考缺失、回退、版本不符或对照状态不为 `equal`，命令返回非零。默认 CI 不安装这些依赖，日志会明确说明未请求原生对照。

## 读取结果

结果目录中的 `demo.json` 是本次运行回执。默认检查可查看 `rows`、`steps`、`fast_runtime` 和 `binary_sha256`。对照模式查看 `results` 中的两个回执以及 `checks.fast` 的状态、首差、覆盖和缺项。对照返回非零时先读已生成的报告。若报告尚未生成，先看构建或启动错误。不要用单次核查的墙钟为引擎排速。
