# ServeFold CPU replay from Git

Start in [modules/replay](../modules/replay) on Linux x86-64 with Python 3.12. The 0.7.0 distribution retains the sf29 package name. Fast needs a C++20 compiler and GNU coreutils when building from Git. The commands below use the replay launcher. To use the unified launcher from the repository root, prefix them with `./servefold audit` instead of `./servefold` and adjust the example paths. The installed command is `servefold audit`.

~~~bash
cd modules/replay
bash sf29/fast/build.sh
./servefold run examples/demo.json --backend fast --audit --fast-target 0.31.0 --out demo-fast.json
~~~

The audit includes step grants, victims, page counts, withdrawals and per-request token times. Each command writes a new output file. A virtual executor supplies scripted output IDs. Time is determined by the input cost model.

| Target for Fast | Reference | Accelerated variant |
|---|---|---|
| a772dcc2 (default) | native with pinned PR tree | depth or hybrid |
| e14cdc39 | native with earlier PR tree | depth or hybrid |
| 0.31.0 | release, CPU wheel | release-step or release-depth |
| 0.30.0 | release, separate CPU wheel | release-step or release-depth |

Set the reference and the Fast target separately. See [environments](../modules/replay/ENVIRONMENT.md) and [version selection](../modules/replay/PORTABILITY.md). FCFS and priority are implemented, including ordered preemption and same-step grant withdrawal. An ordered audit can find changes hidden by latency aggregates.

~~~bash
export SF29_RELEASE_VERSION=0.30.0+cpu
export SF29_RELEASE_PYTHON=/path/to/env030/bin/python
./servefold compare examples/demo.json --fast-target 0.30.0 --backends release release-step release-depth fast --out comparison.json
~~~

For the pinned a772dcc2 local prefill policy, a full cold audit at interval 1 can bound the first changed step for other intervals offline.

~~~bash
./servefold run examples/demo.json --backend native --audit --out baseline.json
./servefold intervals examples/demo.json --reference baseline.json --values 1 2 8 --out ranges.json
~~~

Use the same input as the baseline. Inspect eligibility and each returned range. Unknown requires a fresh run. The result applies to the recorded observations at a fixed revision. It does not synthesize the new trajectory after a difference. See the [research command](../modules/replay/PORTABILITY.md#local-prefill-intervals).
