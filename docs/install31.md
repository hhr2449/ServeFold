# 安装与搬移 ServeFold 0.7.0

## 从离线包开始

使用 Linux x86-64 或 WSL 的 Linux 文件系统，准备 Python 3.12 或更高版本、标准库 venv 和 SQLite 3.15 以上、Bash、GNU coreutils、glibc 和 libstdc++。构建机的编译器和 glibc 记录在 `BUNDLE.json`。如果目标机缺少对应的运行库版本，可在目标系统用下文的源码构建。安装不调用 pip。历史 CPU 模拟和 Fast 可以离线使用。

先从可信渠道取得包和预期摘要。将发行文件放在同一目录，在该目录执行以下命令。校验清单用于发现传输与存储损坏。安装目标必须尚不存在。

~~~bash
sha256sum -c SHA256SUMS
python3 -I -B ServeFold.pyz --check
python3 -I -B ServeFold.pyz ./sf
python3 -I -B ServeFold.pyz ./sf --check
./sf/bin/servefold --version
./sf/bin/servefold catalog
./sf/bin/servefold doctor
~~~

归档检查核对文件名、摘要与启动程序。加上安装路径时还会检查安装内容、可执行权限、SDK 搜索路径和 CLI 版本。若有 `ldd`，还会核对 29 个 ELF 文件的动态依赖。缺少可选 vLLM 环境时，仍可使用 Fast。普通用户无需激活环境或修改全局 PATH。

旧终端可能保留了以前的解释器路径。若搬移后 `doctor` 或 `audit` 提示找不到解释器，运行 `unset SF29_PYTHON` 再试。需要原生对照时，按[升级指南](upgrade31.md)为目标版本选择对应环境。

在一个新的输出目录中试用两种工作流。Fast 使用预定输出词，live24 按动态请求图推进。

~~~bash
S="$PWD/sf/bin/servefold"
mkdir trial && cd trial
"$S" example fast --out job.json
"$S" audit run job.json --backend fast --audit --out result.json
"$S" example joint --out joint.json
"$S" live24 --config joint.json --out joint-output
cd ..
~~~

整树搬移时保留可执行位和符号链接，目标机需有兼容的 Python 与系统库。以下示例在同一系统换目录，`sf-moved` 须为新路径。

~~~bash
mv -T -n sf sf-moved
python3 -I -B ServeFold.pyz sf-moved --check
./sf-moved/bin/python -I -B -c 'import servefold, sf29; print(servefold.__file__, sf29.__file__)'
~~~

- `bin/servefold` 通过自身位置定位 `libexec/servefold`，`bin/python` 用相对路径加载历史 SDK 和 `sf29`。原始示例、文档和清单放在 `libexec/servefold` 下。将用户作业保存在安装树外。
- 发行包不附带 vLLM、模型权重或模拟 PR 的第三方源码。真实控制回放请按 [可选环境](../modules/replay/ENVIRONMENT.md) 配置独立解释器和指定版本。Python 子入口在 `modules/replay/servefold`，统一入口使用 `servefold audit`。
- `bundle.json.source` 和 `source_sha256` 均为源码清单的内容摘要，历史 live24 回执读取前者。`revision` 单独记录 Git 提交。保留入口与旧结果各自的版本标识。

## 从源码构建

准备 GNU Make、GCC/G++（C++20）、Bash、GNU coreutils 和 Python 3.12。直接在干净 Git 检出目录或解出的发行源码中运行。以下命令在新目录生成发行文件，源码目录仍可用于开发。

~~~bash
tar -xzf source.tar.gz
cd servefold-0.7.0
python3 -I -B packaging/v31/build.py ../artifacts --jobs 2
cd ../artifacts
sha256sum -c SHA256SUMS
python3 -I -B ServeFold.pyz ../sf-from-source
~~~

构建器在独立临时目录运行 `make research24` 以及 Fast 的双页长构建，生成 SDK 封印、源码压缩包、带清单的安装器和校验文件。仅导出源码用 `--source-only`。从 Git 工作树导出以已跟踪且无修改的文件为准。无 Git 元数据的普通 `git archive` 解包需提供 `--revision` 和完整提交号，只使用该提交的干净导出，勿夹带个人工作目录。正式源码归档自带 `SOURCE31.json`，重建时核对文件与摘要。

只需在源码树直接使用 Fast 时可执行下面两条命令。

~~~bash
bash modules/replay/sf29/fast/build.sh
./servefold audit --help
~~~

如需在源码树运行历史模拟，再执行以下命令。

~~~bash
make -j2 CXX=g++ 'CXXFLAGS=-O3 -march=x86-64 -mtune=generic -Wall -Wextra' PYTHON=python3 research24
./servefold doctor
~~~

维护者可传 `--reuse <可信预编源码目录>`。该目录需保留以上两项构建使用的源文件、规则、29 个原生文件和 8 个页内核编译记录。构建器比对原生输入和已有编译记录，核对平台和 Fast 内嵌摘要，重新生成 SDK 封印。仅接受从干净源新编、之后保持不变的本地目录。未附逐项编译记录的可执行文件无法凭 ELF 头证明来源。需要独立重建时省略此选项。

## Installation summary

On Linux x86-64 with Python 3.12+, venv and a compatible C++ runtime, run the first command block from a trusted release directory. Install to a new path. Use `sf/bin/servefold` for commands and `sf/bin/python` for both SDKs. Move the entire prefix on a compatible system, preserve symlinks and executable permissions, then run `python3 -I -B ServeFold.pyz NEW_PREFIX --check`. The bundle includes the historical engines and both Fast page sizes. Native vLLM controls require separate environments. For builds from source, run `python3 -I -B packaging/v31/build.py ../artifacts --jobs 2` in a clean checkout or an extracted release source tree.
