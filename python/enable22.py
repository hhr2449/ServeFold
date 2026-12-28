"""Choose a warm Qwen3-8B decoding configuration from the visible queue only."""
import argparse,json,math
from pathlib import Path
from statistics import mean

def select(model,view):
    if model["schema"]!="ServeFold.enable22/1":raise ValueError("profile")
    if any(view[k]!=model[k] for k in ("family","target")):return dict(status="refused",reason="target")
    if view["contract"]!="length":return dict(status="fallback",action=0,reason="token_identity_uncertified")
    rows=view["visible"];cap=view["pages"];b=len(rows)
    if not (1<=b<=12 and 1<=cap<=288) or any(r.keys()!={"ids","n"} or r["n"]<1 or not r["ids"] for r in rows):
        raise ValueError("visible queue requires ids and max generation length only")
    if sum(len(r["ids"]) for r in rows)>384 or len({tuple(r["ids"][:16]) for r in rows})!=b:
        return dict(status="refused",reason="sharing_or_chunked")
    p=[len(r["ids"]) for r in rows];n=[r["n"] for r in rows]
    plain=sum((x+y+14)//16 for x,y in zip(p,n))
    verify=sum((x+y+17)//16 for x,y in zip(p,n))
    if plain>cap or any(x+y>2048 for x,y in zip(p,n)):return dict(status="refused",reason="ordinary_capacity")
    def kind(ids):
        from specprice22 import feature
        f=feature(ids)
        if f=="other" and any(ids[i:i+2]==ids[-2:] for i in range(len(ids)-2)):return "copy"
        return f
    tags=[kind(r["ids"]) for r in rows]
    def estimate(width,history):
        m=model["pricing"][str(width)]
        pre=min(m["pre"],key=lambda z:abs(sum(p)-z[0]))[1]
        plans=[];draft=[]
        for t,k in zip(tags,n):
            step,q=m["progress"]["fixed" if history else ("other" if t=="copy" else t)]
            if width and not history:
                if t=="copy":step,q=m["progress"]["fixed"]
                if k<=7:step,q=model["short"].get(t,model["short"]["fixed"])
            plans.append(math.ceil((k-1)/step));draft.append(q)
        time=pre;end=[time]*b
        for j in range(max(plans)):
            live=[i for i,h in enumerate(plans) if h>j]
            proposals=sum(draft[i] for i in live)
            time+=min(m["step"],key=lambda a:(abs(a[0]-len(live)),abs(a[1]-proposals)))[2]
            for i in live:end[i]=time
        risk=min(1,max(0,(verify-cap)/max(1,verify-plain)))
        penalty=round(model["short_penalty"]*risk) if width and not history else 0
        return dict(ns=round(mean(end))+penalty,penalty_ns=penalty,rounds=plans)
    a=estimate(0,False);z=estimate(3,False);g=estimate(3,True)
    threshold=a["ns"]*0.97
    rate=model["history"]
    draft=sum(rate.get(t,rate["fixed"])[0] for t in tags)
    accepted=sum(rate.get(t,rate["fixed"])[1] for t in tags)
    return dict(status="forecast",action=3 if z["ns"]<threshold else 0,
        ordinary=a,ngram=z,types=tags,plain_pages=plain,verify_bound=verify,
        fallback="within_3pct" if abs(z["ns"]-a["ns"])<=0.03*a["ns"] else None,
        baselines=dict(always0=0,always3=3,capacity=3 if cap>=verify else 0,
          fixed_progress=3 if g["ns"]<threshold else 0,
          acceptance=3 if accepted>=0.25*draft else 0,
          rejection=0 if draft-accepted>=0.5*draft else 3))

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("model",type=Path);p.add_argument("view",type=Path)
    args=p.parse_args()
    print(json.dumps(select(json.loads(args.model.read_text()),json.loads(args.view.read_text()))))
