"""Check diagnostic Python callbacks against native choices without reading future requests."""
from pathlib import Path
import json
import sqlite3
import sys
import zipfile

root = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/"python"))
import servefold
from compare20 import request_detail

sample = root/"examples/online20"
dest = Path(sys.argv[1]).resolve()
dest.mkdir(exist_ok=True)
baseline = json.loads((sample/"pool.json").read_bytes())
baseline["trace"]=str(sample/"small.csv")
cases={}
for name in ("rr","least","kv","capped"):
    cfg = baseline | ({"route":name} if name!="capped" else {"policy":str(sample/"capped.py")})
    if name=="kv":
        cfg["period_ns"]=10000000
        cfg["delay_ns"]=2000000
    cases[name]=cfg
    a,b = dest/name, dest/(name+"-views")
    standard = (json.loads((a/"summary.json").read_bytes()) if a.is_dir() else
                servefold.online(cfg,out=a,events=True))
    recorded=servefold.online(cfg,out=b,events=True,views=True)
    assert not (a/"views.jsonl").exists() and recorded["callbacks"]==7
    assert standard["metrics"]==recorded["metrics"]
    for path in ("requests.csv","decisions.csv","events.csv"):
        assert (a/path).read_bytes()==(b/path).read_bytes()
    print(name,standard["callbacks"],recorded["callbacks"],"exact")

base = dest/"least-views"
for name,k in (("same",0),("alternate",1)):
    cell = dest/name
    servefold.online(cases["least"],out=cell,views=True,override={"id":2,"instance":k})
    path = dest/(name+"-diff")
    result=servefold.compare(base,cell,path,ttft_ms=6.5)
    check=result["intervention"]
    assert check["all_worker_views_checked"] and check["later_proposals_changed"]==k
    assert check["send_ns"]==0 and check["by_phase"]["waiting_for_first"]["attempts"]==2
    assert check["by_phase"]["later"]["changed_latency"]==k
    if k:
        assert check["first_changed_proposal"]["id"]==3
        assert check["by_phase"]["waiting_for_first"]["example"]["id"]==0
    else:
        assert check["first_changed_proposal"] is None
    db=sqlite3.connect(path/"evidence.sqlite")
    db.row_factory=sqlite3.Row
    pair=request_detail(db,2)["decisions"]
    assert pair[0]["workers"]==pair[1]["workers"]==[[1,0],[1,0]]
    assert pair[0]["actual"]==0 and pair[1]["actual"]==k
    assert [r["workers"] for r in request_detail(db,4)["decisions"]][0]==[[0,1],[0,0]]
    db.close()
    print(name,check)
config=json.loads((sample/"study.json").read_bytes())
config["trace"]=str(sample/"small.csv")
config["cases"][-1]["policy"]=str(sample/"capped.py")
config["common"]["views"]=True
plan=dest/"plan.json"
plan.write_text(json.dumps(config))
servefold.study(plan,dest/"trial")
archive=dest/"copy.zip"
servefold.export_study(dest/"trial",plan,archive,include_trace=True)
with zipfile.ZipFile(archive) as z:
    z.extractall(dest/"copy")
replayed=servefold.replay(dest/"copy",dest/"restored")
assert replayed["match"]
print("replay",replayed["checked_files"])
