"""Public Ouro roots with delayed tools and live lookup children. Use a new destination."""
from pathlib import Path
import argparse
import hashlib
import json
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from ancestry22 import OURO
from workload import convert,lines,put


def prepare(source,dest,start=24,n=16):
    if hashlib.sha256(source.read_bytes()).hexdigest()!=OURO or n<4:
        raise ValueError("expected public Ouro KVT and at least four rows")
    config=convert(source,dest,start=start,n=n,external_limit_ns=60000000)
    spec=json.loads(config.read_bytes())
    meta=json.loads((dest/"source.json").read_bytes())
    jobs=lines(dest/"jobs.pd")
    templates=lines(dest/"templates.txt")
    rules=lines(dest/"rules.flow")
    steps=lines(dest/"retire.steps")
    rules[0]="2"
    for i in range(n):
        j=i+n
        jobs.append(f"{j} {i} 0 5 17")
        templates.append("-1 0 5 17 0 0")
        rules.extend([f"task {j} {j} 0 0",f"tool {i} {i%2} 260000 150000 0",
                      f"tool {i} {i%2} 110000 -1 30000"])
        steps.extend([f"response {i} 0 0 900",f"response {i} 0 1 700",
                      f"tokens {j} 5 6 7 8 5",f"plan {j} 0 4 4 0 714 6",f"lookup {j} 0 99 7 8 2 99"])
    paths=["2","10000 50000","10000 15000"]
    for i in range(2):
        paths.extend(f"P{i} D{j} "+("1 0" if i==0 else "2 0 1") for j in range(2))
        paths.extend([f"D{i} D{1-i} 1 0",f"D{i} H{i} 1 0",f"H{i} D{i} 1 0"])
    put(dest/"network.paths",paths)
    put(dest/"ranks.memory",["1","17179869184 0 0 0 1048576 0"]*4)
    for filename,content in [("two.pd",jobs),("two.txt",templates),("two.flow",rules),("two.steps",steps)]:
        put(dest/filename,content)
    spec["common"].update(jobs="two.pd",templates="two.txt",rules="two.flow",steps="two.steps",
           memory="ranks.memory",audit=True,execution="step",online=["builtin",100000,70000],
           topology="paths:network.paths",share_links=True,cache=["demand",8,0,0,"copy"],jitter=[1701,50000])
    spec["runs"]={"live":{}}
    spec["rates"]={"live":dict(P0=2,P1=2,D0=3,D1=3)}
    spec["budget"]=dict(cards=4,pages=65536,cost_nano=1000000000)
    meta["derived"]=dict(imported_bindings=meta["bindings_sha256"].copy(),
                         synthetic="tools, retry, child requests, timings, rates, labels and lookup targets")
    for field in ("templates","jobs"):
        meta["bindings_sha256"][field]=hashlib.sha256((dest/spec["common"][field]).read_bytes()).hexdigest()
    for path,obj in [(config,spec),(dest/"source.json",meta)]:
        path.write_text(json.dumps(obj,indent=2)+"\n",encoding="ascii")
    # Every child gets both actions. Retain the original assignment as a control.
    put(dest/"early.plan",[f"{i} 0 {1-i%2}" for i in range(min(n,6))])
    put(dest/"late.plan",[f"{i+n} 0 {p}" for i in range(0,n,2) for p in (0,1)])
    return config


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path)
    p.add_argument("dest",type=Path)
    p.add_argument("--start",type=int,default=24)
    p.add_argument("--n",type=int,default=16)
    print(prepare(**vars(p.parse_args())))
