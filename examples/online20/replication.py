"""Rebuild the four-arm Mooncake replication control from the public source JSONL."""
from collections import Counter
import csv
import json
from pathlib import Path
import struct
import subprocess
import sys

if not sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"python"))
import servefold
from workload import digest

ROOT = Path(servefold.__file__).resolve().parents[1]

SOURCE = "b8cbb061a85206d729d91cdc2981f43c9e0d99209dce588d3af5f7934408b9df"
EXPECTED = "5c4bbfb742fe51b1cd520ba4b379c4668e6941e0bab5b0aa443e8a3ef4431fb2"


def save(path, obj):
    with path.open("x") as f:
        json.dump(obj,f,indent=2)
        f.write("\n")


def prepare(source, output):
    if digest(source)!=SOURCE:
        raise ValueError("expected the Mooncake conversation JSONL pinned in replication20.md")
    tags, freq, rows = {}, Counter(), []
    with source.open() as f:
        for line in f:
            row = json.loads(line)
            p,d = row["input_length"],row["output_length"]
            parent,path = -1,[]
            for block in row["hash_ids"][:p//512]:
                parent=tags.setdefault((parent,block),len(tags))
                path.append(parent)
            freq.update(path)
            rows.append((row["timestamp"],p,d,path))
    shared={k:i for i,k in enumerate(k for k in freq if freq[k]>1)}
    count=len(shared)
    with output.open("xb") as f:
        f.write(struct.pack("<4siii",b"KVT1",1,32*count,count))
        f.write(struct.pack(f"<{count+1}i",*([32]*count),len(rows)+1))
        # Give every arm the same initial warm request before the original workload.
        f.write(struct.pack("<qiiiiii",0,513,1,-1,0,1,0))
        for t,p,d,path in rows:
            keys=[shared[k] for k in path if k in shared]
            ns=(t-rows[0][0])*1000000+100000000
            f.write(struct.pack(f"<qiiiii{len(keys)}i",ns,p,d,-1,0,len(keys),*keys))
    if digest(output)!=EXPECTED:
        raise ValueError("the shared prefix identities or timestamps differ from the reference")
    return len(rows)


def scenario(n):
    nodes=range(0,n-7,8)
    edges=[(0,1),(0,2),(1,3),(2,3),(3,4),(4,5),(5,6),(6,7)]
    return dict(servers=4,setup_ns=100000,page_ns=50000,
                after=[[i+1+a,i+1+b,1000*(i+1)] for i in nodes for a,b in edges],
                tools=[dict(row=i+4,server=i//8%3,duration_ns=5000000,
                            timeout_ns=3000000,retry_server=3) for i in nodes],
                priority=[[i+3,10] for i in nodes])


def run(out,label,graph,n):
    path=out/label
    config=out/(label+".json")
    save(config,graph)
    command=[sys.executable,"-I","-B",ROOT/"servefold","measure","cluster",out/"warm.kvt",
             "--config",out/"pool.json","--interaction",config,"--out",path,
             "--engine","kv-live-step","--route","kv","--clock","position",
             "--admission","known","--requests","--routes"]
    with (out/(label+".log")).open("x") as log:
        subprocess.run(command,check=True,stdout=log)
    info=json.loads((path/"run.json").read_text())
    stats=info["rows"][0]
    with (path/"requests.csv").open() as f:
        rows=sorted(csv.DictReader(f),key=lambda r:int(r["id"]))
    if [int(r["id"]) for r in rows]!=list(range(n+1)):
        raise ValueError(f"{label}: missing or duplicate request ID")
    owners=[int(r["instance"]) for r in rows]
    keep=("done","delivered","p90_ttft_ns","p90_e2e_ns","hit_tokens","initial_hits","preempt",
          "steps","tool_timeouts","copy_pages","copy_refused","flow_end_ns","finish_ns")
    return dict(name=label,used=len(set(owners)),**{k:stats[k] for k in keep}),owners


def main(source, out):
    out.mkdir(parents=True)
    n=prepare(source,out/"warm.kvt")
    save(out/"pool.json",dict(instances=16,batch=8,budget=1024,pages=15816))
    base=scenario(n)
    copies=[dict(at_ns=30000000,source=0,target=i,row=0,pages=32) for i in range(1,16)]
    arms=[]
    for label in ("off","fixed","free","static-rr"):
        graph=dict(base,copies=copies if label in ("fixed","free") else [])
        if label=="fixed":
            graph["owners"]=original
        if label=="static-rr":
            graph["owners"]=[i%16 for i in range(n+1)]
        metrics,owners=run(out,label,graph,n)
        if label=="off":
            original=owners
        metrics["changed"]=sum(x!=y for x,y in zip(original,owners,strict=True))
        if "owners" in graph and graph["owners"]!=owners:
            raise ValueError(f"{label}: fixed assignment changed")
        arms.append(metrics)
        print(label,metrics["used"],metrics["changed"],metrics["p90_e2e_ns"],flush=True)
    with (out/"arms.csv").open("x",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=arms[0])
        writer.writeheader()
        writer.writerows(arms)
    comparisons=[]
    notes={
        "off-vs-fixed":"The same destination per ID isolates copies with routing held fixed. Check completion records as well as copy traffic.",
        "fixed-vs-free":"Both arms request the same copies. Releasing the assignment constraint permits cache and queue feedback, including changes to downstream arrivals.",
        "static-rr-vs-free":"This is a joint change to the route and replication. A difference here cannot isolate the effect of replication."
    }
    for left,right in (("off","fixed"),("fixed","free"),("static-rr","free")):
        tag=left+"-vs-"+right
        data=servefold.compare(out/left,out/right,out/tag,ttft_ms=4000,e2e_ms=20000,note=notes[tag])
        comparisons.append(dict(name=tag,**{k:data[k] for k in ("effect","crossing","first_dispatch_change")}))
    save(out/"summary.json",dict(source=SOURCE,prepared=EXPECTED,arms=arms,comparisons=comparisons))


if __name__=="__main__":
    main(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
