"""Choose a warm decoder, including actual queue order and the single-request page bound."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from enable22 import select
from enablepool22 import estimate,load_model,price

def signature(view):
    return hashlib.sha256(json.dumps(view,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def choose(model,view,scheduler,limits=None):
    if view.keys()!={"family","target","pages","visible","contract"}:
        raise ValueError("only the current queue, budget, contract and target are allowed")
    if view["contract"] not in ("length","exact","suffix"):
        raise ValueError("expected length, exact or suffix")
    # An identity fallback must first establish that ordinary service is even admitted.
    check=select(model["prior"],dict(view,contract="length"))
    if check["status"]=="refused":return check
    rows=view["visible"]
    if limits is not None:
        ttft,e2e=limits
        if min(ttft,e2e)<=0:raise ValueError("positive deadlines required")
        def arm(first,ends):
            late=[i for i,t in enumerate(ends) if first>ttft or t>e2e]
            return dict(first=first,ends=ends,late=late,passes=len(late)*10<=len(ends))
        t0=price(model,0,len(rows),sum(len(x["ids"]) for x in rows),0)
        end0=[t0]*len(rows)
        for step in range(1,max(x["n"] for x in rows)):
            live=[i for i,x in enumerate(rows) if step<x["n"]]
            n=len(live);ns=price(model,0,n,n,0)
            for i in live:end0[i]+=ns
        a=arm(t0,end0)
    def fallback(reason):
        if limits is None:return dict(status="fallback",action=0,reason=reason)
        return dict(status="fallback" if a["passes"] else "refused",
                    action=0 if a["passes"] else None,reason=reason,joint={"0":a},limits_ns=list(limits))
    if view["contract"]!="length":return fallback("token_identity_uncertified")
    # In the last verification three proposed tokens may be charged even
    # when stopping truncates the result. A lone request has no victim to evict.
    need=[len(x["ids"])+x["n"]-1+(3 if x["n"]>1 else 0) for x in rows]
    for i,t in enumerate(need):
        if t>min(2048,view["pages"]*16):
            return dict(fallback("uncovered_verification"),request=i,max_positions=t,individual_pages=(t+15)//16)
    z=estimate(model,view,scheduler)
    if z["status"]=="refused":return z
    if z["status"]=="fallback":
        if limits is not None:return fallback(z["reason"])
        return z
    if limits is None:return z
    b=arm(z["steps"][0]["ns"],z["ends"])
    z.update(joint={"0":a,"3":b},limits_ns=[ttft,e2e])
    if not a["passes"] and not b["passes"]:z.update(status="refused",reason="no_feasible_arm",action=None)
    elif a["passes"]!=b["passes"]:z["action"]=0 if a["passes"] else 3
    return z

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("model",type=Path);p.add_argument("view",type=Path)
    p.add_argument("--joint-ns",nargs=2,type=int,metavar=("TTFT","E2E"))
    args=p.parse_args(argv)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"examples/v21"))
    import spec_pool22
    view=json.loads(args.view.read_bytes())
    z=choose(load_model(args.model),view,spec_pool22,args.joint_ns)
    z.update(input_sha256=signature(view),model_sha256=hashlib.sha256(args.model.read_bytes()).hexdigest(),
             control_sha256=hashlib.sha256(Path(spec_pool22.__file__).read_bytes()).hexdigest())
    print(json.dumps(z))
    return 0

if __name__=="__main__":raise SystemExit(cli(sys.argv[1:]))
