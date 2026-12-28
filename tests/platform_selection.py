"""Cross-check full search, offline choice, early stop and the detailed single-worker engine."""
from pathlib import Path
import csv
import hashlib
import json
import subprocess
import sys

root=Path(__file__).resolve().parents[1]
exe=root/"servefold"
out=Path(sys.argv[1]).resolve()
out.mkdir()
trace=root/"examples/online20/small.csv"
grid=trace.with_name("selection.json")


def call(*args):
    p=subprocess.run([sys.executable,"-B",str(exe),*map(str,args)],text=True,capture_output=True)
    with (out/"execution.log").open("a") as f:
        print(json.dumps(p.args), p.returncode, p.stderr,file=f)
    if p.returncode:
        raise RuntimeError(p.stderr)
    return json.loads(p.stdout)


def load(path):
    with path.open(newline="") as f:
        return sorted(csv.DictReader(f),key=lambda r:int(r["ordinal"]))


def selected(r):
    b=r["best"]
    return (r["decision"],None if b is None else tuple(int(b[k]) for k in ("ordinal","pages","batch","budget")))


def table(folder, engine):
    call("search",trace,"--out",folder,"--grid",grid,"--engine",engine,
         "--requests","--no-batch-reuse","--no-capacity-reuse")
    return load(folder/"surface.csv")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


ref=table(out/"detail","reference")
full=out/"full"
call("search",trace,"--out",full,"--grid",grid,"--engine","auto","--requests")
fast=load(full/"surface.csv")
assert len(ref)==len(fast)==27
fields=("ordinal","pages","batch","budget","chunk","policy","n","done","delivered",
        "p90_ttft_ns","p90_e2e_ns","finish_ns","drain_ns","hit","computed","preempt")
for i,(a,b) in enumerate(zip(ref,fast,strict=True)):
    diffs={k:[a[k],b[k]] for k in fields if a[k]!=b[k]}
    if diffs:
        raise ValueError(f"first outcome difference at ordinal {i}: {diffs}")
    assert digest(out/f"detail/requests_{i}.csv")==digest(out/f"full/requests_{i}.csv"),i

# Inclusive comparisons. The first axis deliberately starts with a larger pool.
report=[]
for tag,ttft in (("loose","100"),("tight","15"),("impossible","0")):
    limits=("--ttft-ms",ttft,"--finish-s","1")
    direct=call("ask",trace,"--grid",grid,"--out",out/tag,*limits)
    offline=call("pick",full/"surface.csv",*limits)
    detailed=call("pick",out/"detail/surface.csv",*limits)
    assert selected(direct)==selected(offline)==selected(detailed)
    feasible=[r for r in ref if int(r["p90_ttft_ns"])<=int(ttft)*10**6 and int(r["finish_ns"])<=10**9]
    size=min((int(r["pages"]) for r in feasible),default=None)
    ties=[int(r["ordinal"]) for r in feasible if int(r["pages"])==size]
    if tag=="impossible":
        assert not feasible and direct["decision"]=="infeasible"
    else:
        assert feasible and selected(direct)[1][0]==min(ties)
        if tag=="loose":
            assert len(ties)>1 and direct["executed"]<len(ref)
    report.append(dict(case=tag,ttft_ms=int(ttft),selected=selected(direct),
                       feasible=len(feasible),minimum_page_ordinals=ties,executed=direct["executed"],
                       states=direct["states"],offline=offline,detailed=detailed))
(out/"selection.json").write_text(json.dumps(report,indent=2)+"\n")
print("27 full request files and all checked outcomes agree")
for r in report:
    print(r["case"],r["selected"],r["minimum_page_ordinals"],r["states"])
