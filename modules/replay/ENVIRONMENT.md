# ServeFold V30 运行环境

面向 Linux x86-64 和 Python 3.12。Fast 需要 C++20 编译器、标准库及 Python。源码目录运行 `bash sf29/fast/build.sh` 生成 P32 和 P64 两份程序。若选择单独的输出目录，可通过 `SF29_FAST` 指定其中的 fast29，fast29-p64 需在同一目录。V29 二进制使用旧输入格式，请按当前源码重新编译。

执行 `./servefold doctor` 检查源码版本、依赖和可执行文件路径。可用状态只检查文件存在和执行权限。compare、corpus、port、diff 在发现差异时会以状态 1 退出，结果文件仍可继续分析。

## 正式发行版与源码修订

[发行路径](sf29/release/README.md)从独立解释器导入 CPU wheel，无需修改已安装的 vLLM。默认 0.31.0+cpu。选择 0.30.0+cpu 时从[官方 CPU 索引](https://wheels.vllm.ai/0.30.0/cpu/vllm/)取与平台匹配的轮包，使用独立的 Python 3.12 环境。实验所用 Linux x86-64 轮包 SHA256 为 0ee75278b3626c5d0b7c310c6d62afae93e900f4eac339c91e333fde5108ed78。Fast 目标另选，严禁混用两版解释器。

~~~bash
export SF29_RELEASE_PYTHON=/path/to/env030/bin/python
export SF29_RELEASE_VERSION=0.30.0+cpu
./servefold compare examples/demo.json --backends release release-step release-depth fast --fast-target 0.30.0 --out example030.json
~~~

源码修订使用下文 a772dcc2 或独立解包的 [e14cdc39](https://codeload.github.com/vllm-project/vllm/tar.gz/e14cdc393bf9ad6c9862d67b729945a012132954)。两者均配套 0.31.0 CPU 扩展。切换修订请新建进程并分别指定 SF29_VLLM_SRC。离线 intervals 仅接收 a772dcc2 的间距 1 冷起点回执。

## 原生控制依赖

- `release` 使用已装的 vLLM 0.31.0+cpu。独立子进程从轮包加载，启动核对 [14 份源文件](sf29/release/pins.json)。可用 `SF29_RELEASE_PYTHON` 指定解释器。详见 [reference](sf29/release/README.md)。
- `native` 和四条加速路径使用同一 vLLM 模拟 PR 的 [a772dcc2](sf29/native/pins.json) 或 [e14cdc39](sf29/native/pins-e14cdc39.json) 两个源码修订，分别从独立进程加载。每个清单核对 24 项。复用 V29 的 CPU 扩展、Torch 2.13.0+cpu 和 Triton 3.8.0+cpu。两组清单不可混用。只在相应 CPU 环境内使用。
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
