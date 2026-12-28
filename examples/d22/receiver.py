"""Standalone two-packet experiment for bin/cluster22, one raw group per arm."""
import csv
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

def execute(profile,binary,folder,strategy,order):
    train=profile["solo" if strategy=="solo" else "pair"]
    lo,hi=train
    delta=hi["bytes"]-lo["bytes"]
    price=hi["transfer"]-lo["transfer"]
    setup=lo["transfer"]-round(Fraction(price*lo["bytes"],delta))
    def project(size,column):
        return round(lo[column]+Fraction((hi[column]-lo[column])*(size-lo["bytes"]),delta))
    sizes=profile["target_bytes"]
    shared=strategy in ("shared","fifo")
    # The two packets form a single dependent group. Both are posted at t=0.
    # Keep source, transport, registration and consumption clocks distinct.
    graph=[]
    for i,size in enumerate(sizes):
        graph.append(f"N 0 -1 0 {size} 0 0 {size} 0 1 {0 if shared else i}")
    mapping={}
    for index,i in enumerate(order):
        reg=project(sizes[i],"ready")
        rest=project(sizes[i],"service")-reg
        device=i if strategy=="parallel" else 0
        deps=[0,1] if index==0 or strategy=="parallel" else [len(graph)-1]
        k=len(graph)
        graph.append(f"C 0 {device} {k} 1 {reg} 0 1 {len(deps)} 0 "+" ".join(map(str,deps)))
        graph.append(f"C 0 {device} {k+1} 1 {rest} 0 1 1 0 {k}")
        mapping[i]=k
    stem=strategy+("_long" if order[0] else "_short")
    with (folder/(stem+".plan")).open("x") as f:
        print(delta,2,1,1,len(graph),file=f)
        print(setup,price,setup,price,1,-1,0,0,-1,file=f)
        print(*graph,sep="\n",file=f)
    args=[str(binary),stem+".plan",stem,"fifo" if strategy=="fifo" else "weighted"]
    subprocess.run(args,cwd=folder,check=True)
    with (folder/stem/"tasks.csv").open() as f:
        records=list(csv.DictReader(f))
    rows=[]
    for i in range(2):
        k=mapping[i]
        receive=int(records[i]["end_ns"])
        start=int(records[k]["start_ns"])
        registered=int(records[k]["end_ns"])
        assert registered==int(records[k+1]["start_ns"]) and start>=receive
        rows.append(dict(receive=receive,wait=start-receive,registered=registered,
                         completion=int(records[k+1]["end_ns"])))
    return dict(rows=rows,argv=args)

def run(plan,out,binary):
    binary=binary.resolve(strict=True)
    raw=plan.read_bytes()
    data=json.loads(raw)
    out.mkdir()
    result=dict(plan=sha256(raw).hexdigest(),native=sha256(binary.read_bytes()).hexdigest(),units="ns",arms={})
    for name in ("pair","shared","fifo","solo","parallel"):
        short=execute(data,binary,out,name,[0,1])
        # Two independent D workers induce no service order.
        long=short if name=="parallel" else execute(data,binary,out,name,[1,0])
        result["arms"][name]=dict(short=short,long=long)
    (out/"forecast.json").write_text(json.dumps(result,indent=2)+"\n")
    return result

if __name__=="__main__":
    run(*map(Path,sys.argv[1:]))
