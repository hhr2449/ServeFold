"""Bring a workflow22 packed group into J1 and check the baseline before intervening."""
import argparse
import csv
import json
from pathlib import Path
import struct
import sys

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
from workload import digest
from parents23 import rows,save
import j1_23 as j1


def convert(root,out,cell):
    receipt = json.loads((root/"timing.json").read_bytes())
    if receipt["answer"]!=digest(root/"decision.json"):
        raise ValueError("workflow decision differs from original receipt")
    record = json.loads((root/"decision.json").read_bytes())
    meta = record["source"]
    if meta["kind"]!="packed" or meta["private"]:
        raise ValueError("requires workflow22 packed with group-shared prompts")
    ref = record["cells"][j1.number(cell,0,len(record["cells"])-1)]
    files = {"ids":"ids.csv","graph":"interaction.txt","task":"trace.kvt",
             "requests":f"c{cell}/requests.common.csv","decisions":f"c{cell}/decisions.common.csv"}
    for field,name in files.items():
        expected = meta[field] if field in ("ids","graph","task") else ref[field]
        if digest(root/name)!=expected:
            raise ValueError(f"workflow identity changed: {name}")
    labels = list(rows(root/"ids.csv"))
    n = meta["n"]
    if len(labels)!=n or len({r["external"] for r in labels})!=n:
        raise ValueError("incomplete or duplicated workflow identities")
    edges = [[] for _ in range(n)]
    incoming = [0]*n
    with (root/"interaction.txt").open() as f:
        if list(map(int,next(f).split()))!=[0,meta["edges"],0,0,0,0,0,1000]:
            raise ValueError("expected a static workflow dependency graph")
        for line in f:
            p,i,d = map(int,line.split())
            if not 0<=p<i<n or d<0:
                raise ValueError("expected forward parent edges and nonnegative tool delays")
            edges[p].append((i,d))
            incoming[i] += 1
    if sum(incoming)!=meta["edges"]:
        raise ValueError("incomplete graph")
    instances,route,pages,batch,budget = ref["cell"]
    j1.number(instances,2,4)
    out.mkdir(parents=True)
    with (root/"trace.kvt").open("rb") as src,(out/"input.kvt").open("wb") as dst:
        header = src.read(16)
        magic,apc,_,widths = struct.unpack("<4siii",header)
        if magic!=b"KVT1" or apc!=1:
            raise ValueError("expected APC KVT1")
        dst.write(header)
        dst.write(src.read(4*widths))
        if struct.unpack("<i",src.read(4))[0]!=n:
            raise ValueError("trace length differs from mapping")
        dst.write(struct.pack("<i",n))
        for i,r in enumerate(labels):
            _,p,d,tree,num = struct.unpack("<qiiii",src.read(24))
            if (tree,num,i,p,d,incoming[i])!=(-1,0,*map(int,(r["id"],r["prompt"],r["output"],r["parents"]))):
                raise ValueError(f"unexpected task at row {i}")
            dst.write(struct.pack("<qiiii",int(r["root_ns"]),p,d,0,len(edges[i])))
            for child,lag in edges[i]:
                dst.write(struct.pack("<iq",child,lag))
            m, = struct.unpack("<i",src.read(4))
            dst.write(struct.pack("<i",m))
            dst.write(src.read(4*m))
    with (out/"tree_ids.csv").open("w",newline="",encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id","external_id","group"])
        w.writerows((r["id"],r["external"],r["group"]) for r in labels)
    cfg = dict(trace="input.kvt",arrivals="parents",route=route,batch_alias=True,advance23="buffer",
               pool=dict(instances=instances,pages=pages,batch=batch,budget=budget))
    save(out/"base.json",cfg)
    save(out/"origin.json",dict(source=meta,cell=cell,decision=digest(root/"decision.json"),
         ids=digest(out/"tree_ids.csv"),tree=digest(out/"input.kvt"),baseline=ref))
    return record,labels,cfg


def compare(root,out,cell):
    mappings = {
        "requests":dict(send="arrival_ns",admit="admit_ns",first="first_ns",finish="finish_ns",
                        hit="hit_tokens",preempt="preemptions"),
        "decisions":{}}
    checks = {}
    for name,mapping in mappings.items():
        expected = list(rows(root/f"c{cell}"/(name+".common.csv")))
        actual = list(rows(out/"base"/(name+".csv")))
        if len(expected)!=len(actual):
            raise ValueError(f"row count changed in {name}")
        first = None
        changed = 0
        for i,(old,new) in enumerate(zip(expected,actual)):
            diff = {k:[x,new[mapping.get(k,k)]] for k,x in old.items() if x!=new[mapping.get(k,k)]}
            if diff:
                changed += 1
                if first is None:
                    first = dict(index=i,id=old["id"],fields=diff)
        checks[name] = dict(compared=len(expected),changed=changed,first=first)
    save(out/"alignment.json",checks)
    return checks


def apply_action(out,record,labels,cfg,target,instance):
    import recover_tree23
    i = next((k for k,r in enumerate(labels) if r["external"]==target),None)
    if i is None:
        raise ValueError(f"unknown sample: {target}")
    replicas = cfg["pool"]["instances"]
    j1.number(instance,0,replicas-1)
    t,e = [v*1000000 for v in record["slo_ms"]]
    save(out/"frozen.json",dict(cfg,arrivals="frozen",frozen_from="base",override=dict(id=i,instance=instance)))
    j1.run(out/"frozen.json",out/"frozen")
    result = out/"checked"
    checked = recover_tree23.run(out/"base.json",[out/"frozen.json"],result,t,e,record["percent"],out/"tree_ids.csv")
    actual = result/"live-1" if checked["candidates"][1]["method"]=="rerun" else out/"frozen"
    n = len(labels)
    groups = {}
    for j,r in enumerate(labels):
        groups.setdefault(r["group"],[]).append(j)
    data = {}
    baseline = list(rows(out/"base/requests.csv"))
    for key,folder in (("base",out/"base"),("frozen",out/"frozen"),("actual",actual)):
        people = baseline if key=="base" else list(rows(folder/"requests.csv"))
        end = [int(r["finish_ns"]) for r in people]
        duration = [x-int(r["arrival_ns"]) for x,r in zip(end,people)]
        good = {j for j,r in enumerate(people) if int(r["ttft_ns"])<=t and duration[j]<=e}
        previous = set(checked["candidates"][0]["actual"]["passed"])
        def keys(positions):
            return [labels[k]["external"] for k in sorted(positions)]
        data[key] = dict(good=len(good),eligible=len(good)>=checked["needed"],
                         fee_machine_ns=replicas*max(end),end90=sorted(duration)[(9*n-1)//10],
                         successful_groups=sum(all(j in good for j in group) for group in groups.values()),
                         group_finish90=sorted(max(end[j] for j in group) for group in groups.values())[(9*len(groups)-1)//10],
                         changed_send=sum(x["arrival_ns"]!=y["arrival_ns"] for x,y in zip(baseline,people)),
                         changed_route=sum(x["instance"]!=y["instance"] for x,y in zip(baseline,people)),
                         lost=keys(previous-good),recovered=keys(good-previous))
    def choose(key):
        options = [k for k in ("base",key) if data[k]["eligible"]]
        winner = min(options,key=lambda k:(data[k]["fee_machine_ns"],data[k]["end90"]),default=None)
        return "intervention" if winner==key else winner
    answer = dict(id=i,external_id=target,instance=instance,needed=checked["needed"],slo_ms=record["slo_ms"],
                  required_percent=record["percent"],arms=data,frozen_selection=choose("frozen"),
                  selection=choose("actual"),method=checked["candidates"][1]["method"],
                  first=checked["candidates"][1]["first"],source=digest(out/"origin.json"))
    save(out/"selection.json",answer)
    return answer


def run(workflow,out,cell=0,target=None,instance=None):
    root,out = Path(workflow),Path(out)
    if (target is None)!=(instance is None):
        raise ValueError("supply both --target and --instance")
    record,labels,cfg = convert(root,out,cell)
    j1.run(out/"base.json",out/"base")
    checks = compare(root,out,cell)
    if target is None:
        return checks
    if any(check["changed"] for check in checks.values()):
        raise ValueError("baseline disagrees with the workflow, see alignment.json")
    return apply_action(out,record,labels,cfg,target,instance)


def cli(argv):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("workflow",type=Path)
    p.add_argument("out",type=Path)
    p.add_argument("--cell",type=int,default=0)
    p.add_argument("--target",help="external sample key from workflow ids.csv")
    p.add_argument("--instance",type=int,help="destination replica")
    print(json.dumps(run(**vars(p.parse_args(argv))),indent=2))


if __name__=="__main__":
    cli(None)
