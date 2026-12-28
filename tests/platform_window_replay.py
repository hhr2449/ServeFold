"""Replay one relocated multi-window experiment using the installed examples."""
from pathlib import Path
import json
import sys
import zipfile

root = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/"python"))
import servefold

examples = root/"examples/online20"
out = Path(sys.argv[1]).resolve()
out.mkdir()
studies, traces = [], {}
for window,origin in (("small",0),("scale",4_000_000)):
    trace = examples/(window+".csv")
    traces[window] = str(trace)
    plan = json.loads((examples/"study.json").read_bytes())
    plan["window"] = window
    plan["cases"][-1]["policy"] = str(examples/"capped.py")
    plan["common"].update(first_send_ns=origin,period_ns=10_000_000,delay_ns=2_000_000,views=True)
    plan["intervention"] = {"case":"least","first_visible":True}
    servefold.study(plan,out/window,trace=trace)
    studies.append(dict(window=window,study=str(out/window)))

ranking = out/"ranking"
bands = [dict(name="middle",ttft_ms=7,e2e_ms=20,required_percent=80)]
report = servefold.windows(dict(studies=studies,bands=bands,gpu_hour_prices=[0.5,1,2]),ranking)
assert report["first_send_ns"] == {"small":0,"scale":4_000_000}
for included in (False,True):
    label = "full" if included else "external"
    path = out/(label+".zip")
    servefold.export_windows(ranking,path,trace=traces if included else None,include_trace=included)
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        assert sum(n.startswith("inputs/") for n in names) == 2*included
        assert sum(n.startswith("policies/") for n in names) == 1
        for n in names:
            data = z.read(n)
            assert str(root).encode() not in data and str(out).encode() not in data
        z.extractall(out/label)
bad = out/"bad"
try:
    servefold.replay(out/"external",bad,trace=traces | {"scale":traces["small"]})
except ValueError as e:
    assert "scale: workload SHA-256" in str(e) and not bad.exists()
    print(str(e))
else:
    raise AssertionError("accepted another window")
mapping = out/"traces.json"
mapping.write_text(json.dumps(traces))
result = servefold.replay(out/"external",out/"reproduced",trace=mapping)
assert result["match"] and result["decisions"] == report["decisions"]
print(json.dumps(result))
