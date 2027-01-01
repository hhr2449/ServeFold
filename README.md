# ServeFold

**Replay LLM serving workloads on a CPU. See which request changes when you upgrade a scheduler, change a cache budget or route work to a different replica.**

[Download 0.7.0](https://github.com/hhr2449/ServeFold/releases/tag/v0.7.0) · [简体中文](docs/start-zh.md) · [Installation](docs/install31.md) · [Supported workflows](docs/support31.md) · [Contributing](CONTRIBUTING.md)

## Try a scheduler upgrade

A single prompt exceeds a four-token prefill limit. Does the scheduler still apply that limit when the request is alone? Replay the same script under two pinned scheduler behaviors and see when the first token becomes available. No weights, GPU or vLLM installation required.

Download **ServeFold.pyz** from the [release](https://github.com/hhr2449/ServeFold/releases/tag/v0.7.0) to a fresh directory. On Linux x86-64 or WSL with Python 3.12+, venv, Bash and compatible system libraries, use these commands.

~~~bash
python3 -I -B ServeFold.pyz --check
python3 -I -B ServeFold.pyz ./sf
export PATH="$PWD/sf/bin:$PATH"
servefold example upgrade --out solo.json
servefold audit upgrade solo.json --from 0.30.0 --to 0.31.0 --ttft-ms 7 --out upgrade-report
~~~

Open `upgrade-report/report.html`. With a 5 ms step clock, the first token arrives after 15 ms under 0.30.0 and after 5 ms under 0.31.0. [Check either prediction with the corresponding vLLM CPU engine](docs/upgrade31.md). The times here are simulated. Use matched measurements before making hardware claims.

## Choose the execution path

| Goal | Command | What the result tells you |
|---|---|---|
| Screen a scripted workload | `servefold audit run` with `--backend fast` | Independent C++ replay for a named target |
| Verify decisions | `servefold audit compare` | First observed difference against a selected reference |
| Rank cache budgets | `servefold audit scan` | Separate a screened nomination from a reference-checked recommendation |
| Reuse a stored trace | `servefold audit intervals` or `audit history` | Identify where changed policy or pricing needs another run |
| Evaluate dynamic workflows and disaggregated serving | `servefold live24`, `batch24`, `study24` | Simulate dependency release, contention and deployment alternatives |
| Carry a compatible load between models | `servefold audit bridge` | Expose preserved inputs and model differences |

Run `servefold doctor` to inspect installed components, `servefold example --list` to copy a starting case or `servefold catalog` for the complete command index. Historical `run`, `compare` and `replay` retain their original meanings. The `audit` commands use scripted token IDs and their own model contract.

## Another question you can ask

What happens to the rest of the queue when you send one request to a different GPU? ServeFold replays a workload, changes one dispatch and lets later scheduling decisions respond to the new state. You can trace the effect on individual requests, check latency targets and compare the cost of the configurations that pass.

The first study runs on a Linux CPU with 12 synthetic requests. It requires no model weights, GPU or inference service.

## Build from source

Use Linux x86-64 or WSL Ubuntu on the Linux filesystem. Install Git, GNU Make, GCC and G++ with C++20 support, coreutils, Python 3.12+ and SQLite 3.15+. Some optional trace readers require PyArrow.

```sh
git clone https://github.com/hhr2449/ServeFold.git
cd ServeFold
bash modules/replay/sf29/fast/build.sh
./servefold --version
# Build the other CPU models for the legacy and live service workflows.
make -j2 PYTHON=python3 research24
```

For the [two-replica cache example](examples/upstream-studies/vllm-69910/README.md) alone, `make head` builds the single engine it needs. For the offline installer and Python APIs, follow the [packaging guide](docs/install31.md).

## Route one request

Run in the repository root. Use fresh output paths for every run.

```sh
R=examples/research22
./servefold research --config "$R/two-windows.json" \
  --trace "$R/two-windows.csv" --out demo --html demo.html > result.json
python3 - <<'PY'
import json
from pathlib import Path
result = json.loads(Path("result.json").read_bytes())["result"]
for window in result["windows"]:
    for row in window["rows"]:
        print(window["window"], row["candidate"], row["good"], row["needed"])
print(result["all_windows_cost"])
PY
```

Open `demo.html` locally. Each window starts cold. A request passes if **both** its first token arrives within 10 ms and its last token within 20 ms. The 80% target requires at least five of the same six requests to pass both limits in each window.

| Policy | Window 0 | Window 1 |
| --- | ---: | ---: |
| One replica, either policy | 0/6 | 0/6 |
| Two replicas, least load | 4/6 | 2/6 |
| Two replicas, KV affinity | 3/6 | 3/6 |

Under this synthetic clock, no candidate meets the original goal. The bundled 20/30 ms review selects two replicas with least-load routing. The intervention moves only `beta-00` in window 1 from replica 0 to replica 1. Look at `demo/w1/m2/control/alternate-diff/impact.csv` to see who else was affected. Match records by window and request ID. Both windows contain a local ID of zero.

## Choose a workflow

| Question | Starting point |
| --- | --- |
| How do chunked prefill, admission, page reuse and preemption interact? | [Scheduler semantics and clocks](docs/semantics.md) · [Shared prefixes](docs/prefix.md) |
| Can one deployment meet a joint service target across different windows? | [Two-window configuration](examples/research22/two-windows.json) · [Trace and intervention guide](docs/transfer22.md) |
| Which requests change after an intervention? | [Paired replay](docs/research22.md) · [Multiple intervention points](docs/sweep22.md) |
| Can a stored run answer a new latency target? | [Exact statistics and archive formats](docs/metrics22.md) |
| How do I model placement, resource contention, prefill/decode separation and generation? | [Workflows](docs/workflows22.md) · [Distributed execution](docs/pd20.md) · [Decoding choices](docs/decoder-set22.md) |
| How do I import public workloads? | [Trace adapters](experiments/workflow22/README.md) · [Input preparation](docs/ingest20.md) |

## Questions from upstream projects

In one [vLLM routing example](examples/upstream-studies/vllm-69910/README.md), affinity saves 640 prefill tokens but places eight returning requests on a replica with six slots. The example shows how output length can reverse the latency comparison. The [case index](examples/upstream-studies/README.md) also covers capacity search, missing metrics, sample budgets and clock boundaries. It separates simulated evidence from independent measurements and links to the original discussions.

## Scope and evidence

- ServeFold uses supplied arrival times, lengths, policies and timing models. Some workflows also model dependencies and online feedback. Each workflow has its own supported combinations.
- The engines can advance stable execution spans, reuse eligible state and recheck thresholds from archived results. Savings depend on workload and output requirements. [Reuse conditions](docs/reuse22.md) describe the limits.
- A correct scheduling replay can still miss a real device deadline. Check the [timing model](docs/device.md) and [held-out examples](docs/holdout22.md) before using a prediction for deployment.
- The [public source notes](docs/public-source.md) identify omitted inputs, the original validation scope and optional dependencies. Some older manuals refer to separate research archives. Only load trusted native plugins and Python policies.

## License

ServeFold's original software and documentation are available under [Apache-2.0](LICENSE). See [NOTICE](NOTICE) for dataset attribution, measurement fixtures and optional third-party dependencies. ServeFold is independent of the vLLM project.
