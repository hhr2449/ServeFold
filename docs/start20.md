# ServeFold · CPU simulation of LLM serving

Replay a trace, write an online policy and find out which requests gained or lost when one assignment changed. The examples run on Linux x86-64 or WSL with no network, weights or external Python packages. The simulator takes request arrivals and token counts as input. For a device decision you will also need evidence for the matching hardware and model.

[中文实操](tutorial20-zh.md) · [Install and build](platform20.md) · [Choose an execution path](modes20.md) · [Package contents](contents20.md)

## Run the internal bundle

Start in an empty working directory containing ServeFold.pyz. Keep example files together. Use a new result path for every command except an explicit resume.

~~~sh
python3 -I ServeFold.pyz ./sf
./sf/bin/servefold demo --out first
cp -r sf/libexec/servefold/examples .
./sf/bin/servefold study --config examples/online20/study.json --out study
./sf/bin/servefold explore study --port 0
~~~

Open the printed loopback address. Select the alternate control, navigate to the first worker change and inspect that request. Switch to the original-worker control. The two experiments let you separate the effect of overriding a decision from the effect of sending it elsewhere. Compare both new misses and recoveries. Stop the viewer with Ctrl+C.

To work from source, use `make` at the repository root and `./servefold` in place of `./sf/bin/servefold`. Use `make pages` for the optional page variants. To use the installed Python API in a script run `./sf/bin/python -I script.py`. For scripts that reference a configuration, paths inside a JSON file resolve from that file. CLI overrides and paths inside in-memory SDK dictionaries resolve from the working directory.

## Choose a question

|Question|Starting point|
|---|---|
|How do I load my own shared requests or a window of Qwen Bailian B?|[CSV and JSONL ingestion](ingest20.md)|
|Can a follow-up reuse pages completed during an earlier reply?|[Conversation history and dependencies](turns20.md)|
|How many pages do I need? Can I stop after a feasible prefix of the grid?|[Single-worker selection](study20.md#single-worker-selection) and [multi-worker search](api18.md)|
|Can a policy choose a worker with no cached prefix?|[Python callback and visibility](online20.md) and [native callback](router20.md)|
|Can I change the next grant, defer admission, replace the batch clock or choose an eviction?|[Build extensions](extensions20.md)|
|Which requests miss a deadline and when did the two runs diverge?|[Explorer](explorer20.md) and [replication experiment](replication20.md)|
|What happens when tools time out or capacity changes?|[Graph and retry](online20.md#graph-feedback-and-retries) and [scaling](elastic20.md)|
|Does a shorter request latency also finish a generation step earlier?|[Ouro group synchronization](groups20.md)|
|Will the same choice work across traces, prices and objectives?|[Resumable study](study20.md), [window ranking](windows20.md) and [bounded losses](counter20.md)|
|How do I check device forecasts?|[Import evidence](evidence20.md) and [timing limits](device.md)|

## Work through a notebook

Copy examples/online20/reroute.ipynb beside the sf directory and run it with an existing local notebook kernel in this directory. A standard Python interpreter can also execute the bundled code cells, in order. Run only notebooks whose code you trust.

~~~sh
./sf/bin/python -I - <<'PY'
import json
from pathlib import Path
notebook = json.loads(Path("examples/online20/reroute.ipynb").read_text())
for cell in notebook["cells"]:
    if cell["cell_type"] == "code":
        exec(compile("".join(cell["source"]), cell["id"], "exec"))
PY
~~~

The notebook uses an in-process callback for an equivalence check. For a portable experiment save a self-contained policy file, follow the [export instructions](study20.md#move-a-study-to-another-directory), and retain the matching build and input hash.
