"""Compare a real J1 intervention against a deliberately frozen arrival schedule."""
import csv
import json
import shutil
import struct
from itertools import zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory

from api18 import load_config
from workload import digest
import j1_23 as j1


def save(p,data):
    p.write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")


def rows(p):
    with p.open() as f:
        yield from csv.DictReader(f)


def graph(trace):
    """Decode only the parent and floor fields of the KVT1 consumed by J1."""
    with trace.open("rb") as f:
        _,_,_,n = struct.unpack("<4siii",f.read(16))
        f.seek(4*n,1)
        total, = struct.unpack("<i",f.read(4))
        edges = [[] for _ in range(total)]
        for i in range(total):
            floor,_,_,tree,n = struct.unpack("<qiiii",f.read(24))
            for _ in range(n):
                child,delay=struct.unpack("<iq",f.read(12))
                edges[child].append((i,delay))
            runs, = struct.unpack("<i",f.read(4))
            f.seek(4*runs,1)
            yield tree,floor,edges[i]


def first_event(a,b):
    for x,y in zip_longest(rows(a/"events.csv"),rows(b/"events.csv")):
        if x!=y:
            return dict(base=x,live=y)
    return None


def read_arm(folder):
    req = list(rows(folder/"requests.csv"))
    release = list(rows(folder/"arrivals.csv"))
    flows = {int(f["id"]):f for f in rows(folder/"transfers.csv")}
    peak = {}
    for part in rows(folder/"slices.csv"):
        i = int(part["transfer_id"])
        peak[i] = max(peak.get(i,0),int(part["contenders"]))
    return req,release,flows,peak


def compare(root,target):
    arms = ("base","live","frozen")
    data = {k:read_arm(root/k) for k in arms}
    first = first_event(root/"base",root/"live")
    if first and any(z is None or z["kind"]!="dispatch" or int(z["id"])!=target
                     for z in first.values()):
        raise ValueError("first event difference is not the nominated dispatch")
    total = {}
    for k in arms:
        req,release,flows,peak = data[k]
        total[k] = dict(drained_ns=max(int(r["finish_ns"]) for r in req),
                        transfers=len(flows),peak_contenders=max(peak.values(),default=0))
    descendants = set()
    changed_arrival = []
    changed_route = []
    early,late = [],[]
    with (root/"propagation.csv").open("w",newline="") as f:
        writer = csv.writer(f)
        fields = ["arrival_ns","instance","critical_parent","admit_ns","first_ns","finish_ns",
                  "hit_tokens","computed","preemptions","transfer_pages","contenders"]
        writer.writerow(["id","tree","descendant","floor_ns"]+
                        [f"{k}_{x}" for k in arms for x in fields]+
                        ["arrival_delta_ns","service_delta_ns","finish_delta_ns","frozen_error_ns",
                         "frozen_barrier_error_ns"])
        for i,(tree,floor,edges) in enumerate(graph(root/"input.kvt")):
            if any(p==target or p in descendants for p,_ in edges):
                descendants.add(i)
            line = [i,tree,int(i in descendants),floor]
            for k in arms:
                req,release,flows,peak = data[k]
                r,g = req[i],release[i]
                required,parent = max([(floor,-i-1)]+[(int(req[p]["finish_ns"])+lag,-p) for p,lag in edges])
                actual = int(r["arrival_ns"])
                if int(r["id"])!=i or int(g["id"])!=i or int(g["required_ns"])!=required:
                    raise ValueError(f"{k} row {i} has inconsistent identity or barrier")
                if k!="frozen" and (actual!=required or int(g["critical_parent"])!=(-1 if parent==-i-1 else -parent)):
                    raise ValueError(f"{k} row {i} violates live dependency")
                if k=="frozen":
                    if actual!=int(data["base"][0][i]["arrival_ns"]):
                        raise ValueError(f"row {i} was not frozen")
                    error = actual-required
                    if error<0:early.append(i)
                    if error>0:late.append(i)
                line.extend([actual,r["instance"],g["critical_parent"],r["admit_ns"],r["first_ns"],
                             r["finish_ns"],r["hit_tokens"],r["computed"],r["preemptions"],
                             flows[i]["pages"] if i in flows else 0,peak.get(i,0)])
            x,y,z = (data[k][0][i] for k in arms)
            arrival = int(y["arrival_ns"])-int(x["arrival_ns"])
            finish = int(y["finish_ns"])-int(x["finish_ns"])
            if arrival:changed_arrival.append(i)
            if x["instance"]!=y["instance"]:changed_route.append(i)
            writer.writerow(line+[arrival,finish-arrival,finish,int(z["finish_ns"])-int(y["finish_ns"]),error])
    return dict(target=target,first_difference=first,arms=total,
                changed_arrivals=changed_arrival,changed_routes=changed_route,
                frozen_early=early,frozen_late=late,
                live_drain_delta_ns=total["live"]["drained_ns"]-total["base"]["drained_ns"],
                frozen_drain_delta_ns=total["frozen"]["drained_ns"]-total["base"]["drained_ns"])


def run(config,out):
    """Produce ordinary per-arm J1 records with an independent barrier check."""
    config,out=Path(config),Path(out)
    cfg=load_config(config)
    if (cfg.pop("compare_arrivals",None) is not True or cfg.get("arrivals")!="parents"
            or "override" not in cfg or cfg.get("cancel_ns") or "frozen_from" in cfg):
        raise ValueError("compare_arrivals needs parents, one override and no cancellation or frozen_from")
    source=config.parent/cfg["trace"]
    if out.exists():
        raise FileExistsError(out)
    out.parent.mkdir(exist_ok=True,parents=True)
    with TemporaryDirectory(dir=out.parent) as tmp:
        root=Path(tmp)/"result"
        root.mkdir()
        trace=root/"input.kvt"
        if source.suffix==".txt":
            j1.pack_tree(source,trace)
        elif source.suffix==".kvt":
            shutil.copyfile(source,trace)
        else:
            raise ValueError("compare_arrivals needs a tree .txt or .kvt")
        cfg["trace"]=trace.name
        cut=cfg.pop("override")
        for k,changes in (("base",{}),("live",dict(override=cut)),
                          ("frozen",dict(override=cut,arrivals="frozen",frozen_from="base"))):
            spec=root/(k+".json")
            save(spec,cfg|changes)
            m=j1.run(spec,root/k)
            if m["completed"]!=m["requests"]:
                raise ValueError(f"{k} incomplete: inspect the individual J1 arm before comparing")
        summary=compare(root,cut["id"])
        summary["sha256"]=dict(config=digest(config),source=digest(source),trace=digest(trace),
                               propagation=digest(root/"propagation.csv"),binary=digest(j1.BINARY))
        save(root/"summary.json",summary)
        root.rename(out)
    return summary
