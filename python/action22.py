"""Blind single-dispatch estimate. Only visible page counts and past sends enter the model."""
import argparse,json,tempfile
from pathlib import Path
from free22 import pack,simulate
from device22 import digest

def advise(view,clock,binary):
    load=view["active"];visible=view["visible"];p=view["prompt"]
    if len(load)!=2 or len(visible)!=2 or min(load+visible)<0 or max(visible)>8 or p<129 or p>1184:
        return dict(status="refused",reason="not_two_g2_workers")
    if view["pages"]!=144 or max(load)>32:return dict(status="refused",reason="outside_grid")
    recent=[[],[]]
    for owner,width,hit in view["history"]:
        recent[owner].append(max(1,width-16*hit))
    if any(len(r)<n for r,n in zip(recent,load)):return dict(status="refused",reason="missing_history")
    evidence=[]
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        for j,n in enumerate(load):
            work=(recent[j][-n:] if n else [])+[p-16*visible[j]]
            inp=folder/f"q{j}.kvt"
            # A common historical prior of 20 output tokens, including the first.
            pack(inp,[[0,w,20,-1] for w in work])
            result,_=simulate(binary,clock,inp,folder,144)
            if len(result)!=n+1:raise ValueError("lost request")
            evidence.append(dict(end=result[-1][3],first=result[-1][2],widths=work))
    choice=min(range(2),key=lambda j:(evidence[j]["end"],-visible[j],load[j],j))
    return dict(status="estimate",choice=choice,arms=evidence,assumed_output=20,profile=digest(clock))

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("view",type=Path);p.add_argument("clock",type=Path)
    p.add_argument("--binary",type=Path,default=Path(__file__).resolve().parents[1]/"bin/servefold-H")
    a=p.parse_args(argv)
    print(json.dumps(advise(json.loads(a.view.read_text()),a.clock,a.binary)))
    return 0
if __name__=="__main__":raise SystemExit(cli(__import__("sys").argv[1:]))
