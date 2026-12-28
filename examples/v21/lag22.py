"""Convert the first WEKA six-parent join and its ancestors. Use the exported, hash-bound input."""
import argparse
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import struct
import sys
import tarfile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from workload import put,replies

INPUTS={"trace.csv":"1663f81d7d6717ad5e9a0ce7db686595e01a86102389784303d5c92a60e2c55d",
        "ids.csv":"d114669f586d8e63c10322c8996126e767179486b3f987894ccbc6e2a5a4af5c",
        "graph.json":"a205563fd685b220003885d55192ea449210239a6fff75c28d434c6d62a69902"}


def load(source):
    with tarfile.open(source,"r:gz") as archive:
        files={k:archive.extractfile("agent/"+k).read() for k in INPUTS}
    if {n:sha256(b).hexdigest() for n,b in files.items()}!=INPUTS:
        raise ValueError("expected the published WEKA input projection")
    ids,trace=[list(csv.DictReader(io.StringIO(files[n].decode()))) for n in ("ids.csv","trace.csv")]
    parents=[[] for r in ids]
    for p,c,t in json.loads(files["graph.json"])["after"]:
        parents[c].append((p,t))
    target=next(i for i,ps in enumerate(parents) if len(ps)>=6)
    selected={target}
    for i in range(target,-1,-1):
        if i in selected:
            selected.update(p for p,t in parents[i])
    return ids,trace,parents,sorted(selected)


def convert(source,out):
    ids,trace,parents,selected=load(source)
    index={v:i for i,v in enumerate(selected)}
    models={}
    labels={}
    templates=[]
    jobs=["1 1 0 1"]
    rules=["1"]
    steps=[]
    rows=[]
    for i,x in enumerate(selected):
        r=trace[x]
        p,d=int(r["input_length"]),int(r["output_length"])
        if d>4097:raise ValueError("exceeds frozen generation ceiling")
        keys=[labels.setdefault(int(k),len(labels)) for k in r["prefix"].split()]
        if len(keys)*16!=p:raise ValueError("expected complete sixteen-token pages")
        model=models.setdefault(ids[x]["model"],len(models))
        templates.append((p,keys))
        edges=parents[x]
        pred=index[edges[0][0]] if edges else -1
        root=int(ids[x]["root_ns"])
        jobs.append(f"{i} {pred} {0 if edges else root} {p} 4097")
        rules.append(f"task {i} {i} 0 {model}")
        if not edges:
            rules.append(f"slo {i} {i} 5000000000 5000000000")
        for j,(a,dt) in enumerate(edges):
            if j:
                rules.append(f"edge {index[a]} {i}")
            rules.append(f"lag {index[a]} {i} {dt}")
        steps.extend(replies(i,d,4097,10000+x,[]))
        rows.append([i,x,ids[x]["external_id"],root,p,d,model,len(edges)])
    # Controlled extension to the graph. Only a returned retry releases successors.
    key=index[22]
    rules.extend([f"tool {key} 0 90000000 60000000 0",f"tool {key} 0 30000000 -1 1000000"])
    out.mkdir()
    with (out/"templates.kvt").open("xb") as f:
        n=len(labels)
        f.write(struct.pack("<4siii",b"KVT1",1,n,n))
        f.write(struct.pack(f"<{n+1}i",*([1]*n),len(templates)))
        for p,keys in templates:
            f.write(struct.pack(f"<q5i{len(keys)}i",0,p,4097,-1,0,len(keys),*keys))
    with (out/"observed.csv").open("x",newline="") as f:
        w=csv.writer(f)
        w.writerow("id row external_id root_ns prompt output model parents".split())
        w.writerows(rows)
    put(out/"jobs.pd",jobs)
    put(out/"rules.flow",rules)
    put(out/"retire.steps",steps)
    put(out/"both.plan",[f"{key} 0 0",f"{key} 0 1"])
    put(out/"cluster.cfg",["2 2 10000 50000 1 1 least","16384 1 10000 1000 32768 32768",
                            "16384 1 10000 620000 32768 32768","16384 4 10000 1000",
                            "16384 4 10000 1000","1"])
    put(out/"ranks.memory",["1","17179869184 0 0 0 1048576 0"]*4)
    put(out/"links.paths",["1","10000 50000","P0 D0 1 0","P0 D1 1 0","P1 D0 1 0","P1 D1 1 0",
                          "D0 D1 1 0","D1 D0 1 0","D0 H0 1 0","D1 H1 1 0","H0 D0 1 0","H1 D1 1 0"])
    common=dict(templates="templates.kvt",jobs="jobs.pd",rules="rules.flow",steps="retire.steps",
                memory="ranks.memory",cluster="cluster.cfg",host_pages=2048,execution="step",audit=True,
                share_links=True,topology="paths:links.paths",online=["builtin",10000000,2000000],draft_ns=1000)
    binding={key:sha256((out/name).read_bytes()).hexdigest() for key,name in (
        ("templates","templates.kvt"),("jobs","jobs.pd"),("observed","observed.csv"))}
    source_meta=dict(files=INPUTS,bindings_sha256=binding,base_requests=0,
                     external_slo={"mode":"fixed_root_only","limit_ns":5000000000},count=len(selected),
                     source="WEKA 0000, inferred graph and scoped hashes, 64-token hashes split into four pages",
                     synthetic="timing, prices, delays for the additional tool retry at source 22, reply labels and acceptance")
    spec=dict(common=common,runs={"live":{}},provenance=dict(source="source.json",observed="observed.csv"),
              rates={"live":dict(P0=2,P1=2,D0=3,D1=3)},budget=dict(cards=4,pages=65536))
    for name,data in [("study.json",spec),("source.json",source_meta)]:
        (out/name).write_text(json.dumps(data,indent=2)+"\n",encoding="ascii")
    print(json.dumps(dict(rows=selected,edges=sum(len(parents[i]) for i in selected),cut=key)))


if __name__=="__main__":
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("source",type=Path)
    a.add_argument("out",type=Path)
    convert(**vars(a.parse_args()))
