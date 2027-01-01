# Contributing to ServeFold

Choose a small reproducible serving question. For a scheduling discrepancy, include the smallest synthetic input that triggers it, the expected and observed first change, and the relevant scheduler target. For a performance change, specify the execution path, clock, output fields and whether worker startup and serialization were included.

## Run locally

Use a Linux x86-64 checkout, Python 3.12+, Bash, GNU coreutils, Make and a C++20 compiler. The [release check guide](docs/validation31.md) covers Fast and optional native references.

~~~bash
python3 tests/v31/check.py --build
~~~

Build the full service tree with `make -j2 PYTHON=python3 research24` if your change involves historical or dynamic models. For a change to scripted execution, compare the affected workload with its matching native control where available. State which checks you ran, which you skipped and why. Preserve failed cases when an optimization falls back.

## Submit a change

1. Branch from main and keep the change focused. Explain the expected user-visible behavior.
2. Add or update a small example or regression for the affected workflow. Keep original input identities and clock units explicit.
3. Update [supported workflows](docs/support31.md) if a command, model limit or reference contract changes. Include reproduction steps in the pull request.
4. Share only inputs you have permission to distribute. Remove machine paths and private data from public logs. Keep an unmodified local record of your evidence. Exclude credentials, weights, downloaded wheels and build artifacts.

The project uses [Apache-2.0](LICENSE) for original software and documentation. Identify the origin and applicable terms of any third-party material. See [NOTICE](NOTICE) for the current attribution list.
