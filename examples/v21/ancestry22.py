"""Bounded Ouro KVT intervention with a synthetic content-dependent child."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import workload

OURO = "08109cc988b8b384d51636a6ad00e86451943ff1d8c5e7e13f8d480275b0bed9"


def convert(source,out,*,start=0,deadline_ns=100000000,draft_ns=1000,fee_cap=None):
    if hashlib.sha256(source.read_bytes()).hexdigest()!=OURO:
        raise ValueError("expected the published examples/ouro.kvt")
    if start not in (0,2,4,6):
        raise ValueError("select an adjacent pair in Ouro group zero")
    config = workload.convert(source,out,start=start,n=2,external_limit_ns=deadline_ns)
    s = json.loads(config.read_bytes())
    original = json.loads((out/"source.json").read_bytes())
    meta = dict(original,derived=dict(child=2,context_index=87,parents=[0,1],
                                      imported_bindings=original["bindings_sha256"]))
    for key,item in (("jobs","2 0 0 1 5"),("templates","-1 0 1 5 0 0")):
        dest = out/s["common"][key]
        with dest.open("a",encoding="ascii",newline="\n") as stream:
            print(item,file=stream)
    meta["bindings_sha256"] = {k:hashlib.sha256((out/s["common"][k]).read_bytes()).hexdigest()
                               for k in ("jobs","templates")}
    meta["bindings_sha256"]["observed"] = original["bindings_sha256"]["observed"]
    (out/"source.json").write_text(json.dumps(meta,indent=2)+"\n",encoding="ascii")
    with (out/"rules.flow").open("a",encoding="ascii",newline="\n") as stream:
        print("task 2 2 0 0\nedge 1 2\nscore 0 1\nscore 1 1\nbest 2",file=stream)
    cfg = workload.lines(out/"cluster.cfg")
    cfg[2] = "16384 1 100000000 1000 32768 32768"
    workload.put(out/"asymmetric.cfg",cfg)
    child = ["tokens 2 123","plan 2 0 4 4 0 714 42","context 2 0 87",
             f"next 2 0 {10000+start} 99 99 99",f"next 2 0 {10001+start} 42 42 99",
             "next 2 0 42 7 6 99","next 2 0 6 99 99 99"]
    speculative = workload.lines(out/"retire.steps")
    direct = [line for line in speculative if line.startswith("tokens ")]
    for i,row,_ in workload.records(source,start,2):
        direct.extend(workload.replies(i-start,int(row["output"]),4097,i+10000,[],1,1))
    workload.put(out/"wide.steps",speculative+child)
    workload.put(out/"direct.steps",direct+[line.replace("plan 2 0 4 4","plan 2 0 1 1") for line in child])
    s["common"].update(audit=True,execution="step",cluster="asymmetric.cfg",online=["builtin",0,2],
                       draft_ns=draft_ns)
    s["common"].pop("steps")
    s["runs"] = dict(wide=dict(steps="wide.steps"),direct=dict(steps="direct.steps"))
    if fee_cap is not None:
        workload.put(out/"rank.memory",["1","17179869184 0 0 0 1048576 0"]*4)
        s["common"]["memory"]="rank.memory"
        s["budget"] = dict(cards=4,pages=65536,cost_nano=fee_cap)
        s["rates"] = {name:dict(P0=2,P1=2,D0=3,D1=3) for name in s["runs"]}
    config.write_text(json.dumps(s,indent=2)+"\n",encoding="ascii")
    return config


if __name__=="__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source",type=Path)
    ap.add_argument("out",type=Path)
    ap.add_argument("--start",type=int,choices=[0,2,4,6],default=0)
    ap.add_argument("--deadline-ns",type=int,default=100000000)
    ap.add_argument("--draft-ns",type=int,default=1000)
    ap.add_argument("--fee-cap",type=int)
    args = ap.parse_args()
    print(convert(**vars(args)))
