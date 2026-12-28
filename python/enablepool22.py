"""Predict synchronous n-gram paging via a public scheduling simulator and a prompt continuation hypothesis."""
from statistics import mean
from enable22 import select
from specprice22 import feature
from pathlib import Path
import argparse,json,sys

def price(model,width,b,t,d):
    cell=min(model["prices"][str(width)],key=lambda a:(abs(t-a[1])+abs(d-a[2])*2+abs(b-a[0])*3,abs(b-a[0])))
    return cell[3]

def estimate(model,view,scheduler):
    base=select(model["prior"],view)
    if base["status"]!="forecast":return base
    rows=view["visible"];cap=view["pages"]
    # Only earlier calibration establishes this token family's continuation.
    kinds=[feature(r["ids"]) for r in rows]
    if any(t not in ("cycle","conflict") or tuple(r["ids"][-4:]) not in model["suffixes"][t]
           for t,r in zip(kinds,rows)):
        return dict(status="fallback",action=base["action"],reason="unobserved_suffix",original=base)
    jobs=[dict(**r,step=0) for r in rows]
    def proxy(i,j):
        return jobs[i]["ids"][j%4-4]
    a=scheduler.run(jobs,cap,3,False,proxy)
    steps=[];clock=0;ends=[None]*len(rows);seen=[0]*len(rows)
    for frame in a:
        grants=frame["grants"];b=len(grants);t=sum(g["paid"] for g in grants)
        if t>384:return dict(status="refused",reason="chunked")
        drafts=sum(len(g["draft"]) for g in grants)
        ns=price(model,3,b,t,drafts);clock+=ns
        done=[]
        for g in grants:
            i=g["id"];seen[i]+=len(g["emitted"])
            if rows[i]["n"]==seen[i]:ends[i]=clock;done.append(i)
        steps.append(dict(paid=t,drafts=drafts,finish=done,victims=frame["victims"],ns=ns))
    b=len(rows);first=price(model,0,b,sum(len(r["ids"]) for r in rows),0)
    e=[first]*b
    for j in range(1,max(r["n"] for r in rows)):
        live=[i for i,r in enumerate(rows) if j<r["n"]]
        dur=price(model,0,len(live),len(live),0)
        for i in live:e[i]+=dur
    u=round(mean(e));v=round(mean(ends))
    return dict(status="forecast",action=3 if v<0.97*u else 0,ordinary=u,ngram=v,ends=ends,steps=steps,
          actions=dict(original=base["action"],**base["baselines"],
              majority=3 if kinds.count("cycle")>len(rows)/2 else 0,
              simple=3 if kinds.count("cycle")>len(rows)/2 and min(r["n"] for r in rows)>3 else 0))

def load_model(p):
    model=json.loads(p.read_text())
    model["suffixes"]={k:{tuple(s) for s in v} for k,v in model["suffixes"].items()}
    return model

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("pool","profile","view"):p.add_argument(name,type=Path)
    z=p.parse_args()
    sys.path.insert(0,str(z.pool.resolve().parent))
    import spec_pool22
    print(json.dumps(estimate(load_model(z.profile),json.loads(z.view.read_text()),spec_pool22)))
