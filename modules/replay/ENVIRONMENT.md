# ServeFold V29 运行环境

发布物面向 Linux x86-64，实际使用 Ubuntu 24.04、glibc 2.39、Python 3.12.3（WSL）。Fast 只需兼容的运行库与 Python 标准库。解包根目录运行 `./servefold doctor` 查看两个 C++ 文件、源码和轮包是否就位。doctor 不载入大模型框架，无法替代实际启动。重新编译使用 `bash sf29/fast/build.sh`，编译后用新摘要登记二进制。打包的两个可执行文件适用于解包使用，通过 setuptools 单独安装 Python 包时需另建二进制并设置 `SF29_FAST`。

Fast.3 的两份预编译文件用到 GLIBC_2.34 和 GLIBCXX_3.4.32。doctor 的 available 只检查文件存在和执行权限。旧环境如出现运行库版本不符，请在目标机重编。执行 compare、corpus 或 diff 的脚本若设置 set -e，请显式处理退出码 1，再生成详情页。

## 原生控制依赖

- `release` 使用已装的 vLLM 0.31.0+cpu。独立子进程从轮包加载，启动核对 [10 份源文件](sf29/release/pins.json)。可用 `SF29_RELEASE_PYTHON` 指定解释器。详见 [reference](sf29/release/README.md)。
- `native` 和四条加速路径还需要 [vLLM 模拟分支固定源码](https://github.com/vllm-project/vllm/tree/a772dcc2fc59a838d5ec3f3f56b9588aa0929d98)。本机实测使用 CPU 发行轮包的编译扩展、Torch 2.13.0+cpu、Triton 3.8.0+cpu，PR 原依赖声明不同。启动核实加载路径、包版本、配置及 [21 份关键文件](sf29/native/pins.json)。源码压缩包没有生成的 `_version` 时可能出现版本警告。没有逐项验证其他 ABI。
- 只认已知的 CPU 环境。套件不含这些外部依赖、权重和原始公共负载。给定的模型描述仅用于创建控制对象。按本地环境实际目录设置以下两项，虚拟环境的 Python 路径保留原路径。

```bash
export SF29_PYTHON=/absolute/path/cpu-env/bin/python
export SF29_VLLM_SRC=/absolute/path/pr-src
./servefold doctor
```

## 从已有离线材料组装

[依赖清单](cpu-packages.txt) 取自本次复用的隔离环境。下列命令适用于在包根目录放好兼容的 wheel 目录和可信的固定源码存档。V29 直接复用已有环境，没有另建空环境或重新下载。单独核对依赖包来源后操作。提交档案摘要与发行轮包摘要来自原始备料记录。

```bash
set -eu
echo "f465dde123b048279d741a2d53b8b09cd031bf69e0e876044e07064ee7987ee8  pr.tar.gz" | sha256sum -c -
echo "d1eb6f3b6e548cfe372ecc4c85d0d2aa6986f183a2bfcfccdff93549b5463227  wheels/vllm-0.31.0+cpu-cp38-abi3-manylinux_2_39_x86_64.whl" | sha256sum -c -
python3.12 -m venv cpu-env
export SF29_PYTHON="$PWD/cpu-env/bin/python"
export SF29_VLLM_SRC="$PWD/pr-src"
"$SF29_PYTHON" -m pip install --no-index --find-links wheels -r cpu-packages.txt
mkdir "$SF29_VLLM_SRC"
tar -xzf pr.tar.gz --strip-components=1 -C "$SF29_VLLM_SRC"
pkg=$("$SF29_PYTHON" -IB -c 'import sysconfig; print(sysconfig.get_path("platlib")+"/vllm")')
cp -a "$pkg"/*.so "$pkg/libs" "$SF29_VLLM_SRC/vllm/"
./servefold doctor
```

若需要自行备料，固定 [PR 存档](https://codeload.github.com/vllm-project/vllm/tar.gz/a772dcc2fc59a838d5ec3f3f56b9588aa0929d98) 配合 [vLLM CPU 轮包](https://github.com/vllm-project/vllm/releases/download/v0.31.0/vllm-0.31.0%2Bcpu-cp38-abi3-manylinux_2_39_x86_64.whl)。其余包按清单用相同架构 Python 下载，+cpu 条目使用 PyTorch CPU 索引，其他条目使用 PyPI。
