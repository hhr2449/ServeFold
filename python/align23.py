"""Replay dual-TP1 scheduler measurements, then locate the first behavioral difference."""
import argparse
import csv
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
from j1_23 import ROOT, ROUTES, number, normalize_csv
from api18 import load_config
from workload import digest, inspect

BINARY = ROOT/"bin/align23"


def load(path):
    return json.loads(path.read_bytes())


def table(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def schedule(cfg, edges, n):
    if set(cfg)-{"trace","clock","observed","route","pages","batch_alias","override"}:
        raise ValueError("unexpected align23 option")
    cut = target = -1
    if "override" in cfg:
        cut = number(cfg["override"]["id"],0,n-1)
        target = number(cfg["override"]["instance"],0,1)
    alias = cfg["batch_alias"]
    if type(alias) is not bool:
        raise ValueError("batch_alias expects a bool")
    policy = ROUTES[cfg["route"]]
    lines = [f'{number(cfg["pages"])} {policy} {cut} {target} {int(alias)} {len(edges)}']
    for t,kind,i,ack in edges:
        number(t,0,2**63-1)
        number(i)
        number(ack,0,2**63-1)
        if kind not in ("s","q","b","e") or (kind!="e" and ack):
            raise ValueError("expected s/q/b/e edges, only e accepts a receipt time")
        lines.append(f"{t} {kind} {i} {ack}")
    return "\n".join(lines)+"\n"


def observations(folder,stdout,edges):
    views = table(folder/"views.csv")
    decisions = iter(table(folder/"decisions.csv"))
    victims = {}
    for row in table(folder/"events.csv"):
        if row["kind"]=="preempt":
            key = int(row["time_ns"]),int(row["instance"])
            victims.setdefault(key,[]).append(int(row["id"]))
    lines = iter(stdout.splitlines())
    for t,kind,x,_ in edges:
        if kind=="s":
            d = next(decisions)
            w = views[2*x:2*x+2]
            yield dict(t=t,kind=kind,id=x,active=[int(z["unfinished"]) for z in w],
                       visible=[int(z["visible_prefix_pages"]) for z in w],
                       proposed=int(d["proposed_instance"]),actual=int(d["actual_instance"]))
        elif kind in ("b","e"):
            a,at,k,free,*rest = next(lines).split()
            if (a,int(at),int(k))!=(kind,t,x):
                raise ValueError("native edge stream is out of order")
            row = dict(t=t,kind=kind,worker=x)
            if kind=="b":
                row["grants"] = [list(map(int,rest[i:i+4])) for i in range(0,len(rest),4)]
                row["victims"] = sorted(victims.get((t,x),[]))
            row["free"] = int(free)
            yield row
    for line in lines:
        tag,i,k,h,c,p,first,finish = line.split()
        if tag!="r":
            raise ValueError("unexpected native output")
        yield dict(kind=tag,id=int(i),worker=int(k),hit=int(h),computed=int(c),
                   victims=int(p),first=int(first),finish=int(finish))


def compare(records, expected, output):
    summary = dict(status="match",dispatches=0,steps=0,grants=0,requests=0,first_difference=None)
    if len(records)!=len(expected):
        raise ValueError("incomplete observed ledger")
    for r,y in zip(records,expected):
        if set(r)!=set(y) or any(r.get(k)!=y.get(k) for k in ("kind","t","id")):
            raise ValueError("observed ledger and measured edges do not correspond")
        if r["kind"] in ("b","e") and r["worker"]!=y["worker"]:
            raise ValueError("unexpected measured replica")
    with output.open("w") as f:
        for index,(r,y) in enumerate(zip(records,expected)):
            f.write(json.dumps(r,separators=(",",":"))+"\n")
            if r!=y:
                col = next(k for k in r if r[k]!=y[k])
                got,want = r[col],y[col]
                delta = dict(index=index,kind=r["kind"],field=col)
                delta.update({k:r[k] for k in ("t","id","worker") if k in r})
                if col=="grants":
                    from itertools import zip_longest
                    i,(got,want) = next((i,z) for i,z in enumerate(zip_longest(got,want)) if z[0]!=z[1])
                    delta["grant_index"] = i
                delta.update(observed=want,replayed=got)
                summary.update(status="different",first_difference=delta)
                break
            if r["kind"]=="s":
                summary["dispatches"]+=1
            elif r["kind"]=="b":
                summary["steps"]+=1
                summary["grants"]+=len(r["grants"])
            elif r["kind"]=="r":
                summary["requests"]+=1
    return summary


def run(config,out):
    """Check an observed edge trace. The ledger is never passed to the scheduler."""
    config,out = Path(config),Path(out)
    cfg = load_config(config)
    trace,clock,labels = (config.parent/cfg[k] for k in ("trace","clock","observed"))
    edges = load(clock)
    out.parent.mkdir(parents=True,exist_ok=True)
    if out.exists():
        raise FileExistsError(out)
    with TemporaryDirectory(dir=out.parent) as tmp:
        tmp = Path(tmp)
        inp,ids,origin = normalize_csv(trace,tmp)
        if origin:
            raise ValueError("align23 expects a zero-based trace and relative measured edges")
        payload = schedule(cfg,edges,inspect(inp)["requests"])
        folder = tmp/"native"
        p = subprocess.run([BINARY,inp,folder],input=payload,text=True,capture_output=True)
        if p.returncode:
            raise ValueError(p.stderr.strip() or f"align23 exited with status {p.returncode}")
        actual = list(observations(folder,p.stdout,edges))
        expected = load(labels)
        result = tmp/"result"
        result.mkdir()
        summary = compare(actual,expected,result/"checked.jsonl")
        ids.rename(result/"ids.csv")
        summary["sha256"] = dict(ids=digest(result/"ids.csv"),config=digest(config),trace=digest(trace),packed=digest(inp),clock=digest(clock),
                                 observed=digest(labels),binary=digest(BINARY),checked=digest(result/"checked.jsonl"))
        (result/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
        result.rename(out)
    return summary


def cli(argv):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("config",type=Path)
    p.add_argument("out",type=Path)
    a = p.parse_args(argv)
    print(json.dumps(run(a.config,a.out),indent=2))


if __name__=="__main__":
    cli(sys.argv[1:])
