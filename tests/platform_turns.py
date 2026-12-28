"""The last emitted token is inherited by a child but has no KV in the parent's run."""
import csv
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/"python"))
import servefold

out = Path(sys.argv[1]).resolve()
out.mkdir()
source = root/"examples/online20/turns.json"
input_data = json.loads(source.read_bytes())


def keyed(path):
    with path.open() as f:
        return {int(r["id"]):r for r in csv.DictReader(f)}


results = {}
previous = Path(sys.argv[2]).resolve() if len(sys.argv)>2 else None
for label,extra in (("full",[]),("prompt",["--prompt-only"]),("chunk15",None),("chunk16",None)):
    saved = previous or out
    inputs = saved/(("prompt" if extra is None else label)+"-source")
    if extra is not None and previous is None:
        cmd = [sys.executable,"-B",root/"servefold","turns",source,"--out",inputs,*extra]
        meta = json.loads(subprocess.check_output(cmd))
    else:
        meta = json.loads((inputs/"manifest.json").read_bytes())
    assert meta["rows"]==7 and meta["dependencies"]==4
    if extra is None:
        data = out/label
        cfg = json.loads((inputs/"config.json").read_bytes())
        cfg["interaction"] = str(inputs/"interaction.json")
        cfg["pool"]["chunk"] = int(label[-2:])
        result = servefold.online(cfg,inputs/"trace.kvt",data,events=True)
    else:
        data = saved/label
        result = (json.loads((data/"summary.json").read_bytes()) if previous else
                  servefold.online(inputs/"config.json",out=data,events=True))
    ids = keyed(inputs/"ids.csv")
    req = keyed(data/"requests.csv")
    routes = keyed(data/"decisions.csv")
    assert sorted(req)==sorted(ids)==sorted(routes)==list(range(7))
    prompt = [17,17,17,49,50,50,50]
    outputs = [15,16,16,1,1,1,1]
    visible = [0,0,0,1,2,2,2] if label=="full" else [0,0,0,1,1,1,1]
    expected = [16*k for k in visible]
    # Branch 4 can publish the next shared page before 5 in the same batch.
    if label in ("prompt","chunk16"):
        expected[5] = 32
    assert req[4]["admit"]==req[5]["admit"]
    for i,turn in enumerate(input_data["turns"]):
        assert int(ids[i]["prompt"])==prompt[i] and int(ids[i]["reply"])==outputs[i]
        release = 0 if i<3 else max(turn["release_ns"],int(req[turn["parent"]]["finish"])+turn["lag_ns"])
        assert int(req[i]["send"])==int(routes[i]["send_ns"])==release
        assert int(routes[i]["visible_prefix_pages"])==visible[i],(i,routes[i])
        assert int(req[i]["hit"])==expected[i],(i,req[i])
        assert int(req[i]["computed"])==prompt[i]+outputs[i]-1-expected[i]
    assert result["metrics"]["hit_tokens"]==sum(expected)
    results[label]=dict(hits=expected,visible=visible,metrics=result["metrics"],source=meta["source_sha256"])

assert results["full"]["source"]==results["prompt"]["source"]
bad=[]
for tag,pos,update,msg in (
        ("parent",3,{"parent":3},"earlier parent"),("lag",3,{"lag_ns":-1},"lag_ns"),
        ("namespace",4,{"namespace":2},"inherits"),("token",1,{"append":[True]},"uint32"),
        ("short",2,{"append":[1]},"repeated complete page")):
    data = deepcopy(input_data)
    data["turns"][pos].update(update)
    if tag=="short":
        data["turns"]=data["turns"][:3]
    path=out/(tag+".json")
    path.write_text(json.dumps(data))
    try:
        servefold.turns(path,out/tag)
    except ValueError as exc:
        assert msg in str(exc),str(exc)
        bad.append(tag)
    else:
        raise AssertionError(tag)
    assert not (out/tag).exists()
results["rejected"]=bad
(out/"verification.json").write_text(json.dumps(results,indent=2)+"\n")
print({k:v["hits"] for k,v in results.items() if k!="rejected"},"rejected",bad)
