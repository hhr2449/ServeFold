"""Portable pair-of-requests decision with independent first-person and subsequent-token clocks."""
from pathlib import Path
from statistics import median
import argparse,json
from timing22 import observations,read,sha
RULES=("residual","first_only","nearest","neighbors")

def train(inputs):
    tables={};identity={};source=[]
    for path in inputs:
        d=read(path)
        done=d.pop("done")
        if done["phase"] not in ("fit","test","bounds"):raise ValueError("unexpected source cohort")
        source.append(sha(path))
        for name,item in d.items():
            m=item["meta"]
            if not m["uuid_match"] or m["alias"]!=done["alias"] or m["device_count"]!=1:
                raise ValueError("unverified device")
            bound={k:m.get(k) for k in ("alias","layout","cfg","torch","transformers","vllm","attention")}
            if identity.setdefault(name,bound)!=bound:raise ValueError("incompatible engine")
            for r in item["rows"]:
                observations(r)
                q=tables.setdefault(name,{}).setdefault(r["arm"],[])
                if any(x["p"]==r["p"] for x in q):raise ValueError("repeat length requires its own cohort")
                first=[];steps=[];means=[]
                for z in r["turns"]:
                    a=z["times"][0]
                    first.append(a[0]-z["start"])
                    delays=[b-a for a,b in zip(a,a[1:])]
                    steps.append(delays);means.append(round(sum(delays)/len(delays)))
                gap=r["turns"][1]["start"]-r["turns"][0]["times"][0][-1] if r["arm"]=="serial" else 0
                q.append(dict(p=r["p"],n=r["n"],first=first,steps=steps,means=means,gap=gap))
    return dict(schema="ServeFold.lead22/1",unit="ns",groups=tables,identity=identity,sources=source)

def local(xs,ys,p,rule):
    v=dict(zip(xs,ys))
    a=max(x for x in xs if x<=p);b=min(x for x in xs if x>=p)
    interp=v[a] if a==b else v[a]+(p-a)*(v[b]-v[a])/(b-a)
    if rule=="nearest":return v[min([a,b],key=lambda t:abs(t-p))]
    if rule=="neighbors":return max(v[a],v[b])
    if rule=="first_only":return round(interp)
    slope=median((v[y]-v[x])/(y-x) for x,y in zip(xs,xs[1:]))
    trend=median(v[x]+slope*(p-x) for x in xs)
    return max(1,round(trend+(interp-trend)/4))

def select(arms,first_ns,last_ns):
    for key in ("serial","batch"):
        r=arms[key]
        if r["first"][0]<=first_ns and max(r["last"])<=last_ns:return key

def forecast(model,group,p,n,first_ns,last_ns,rule="residual"):
    if model["schema"]!="ServeFold.lead22/1" or rule not in RULES or min(p,n)<1 or min(first_ns,last_ns)<0:
        raise ValueError("invalid request")
    if group not in model["groups"]:return dict(status="refused",reason="unknown_engine_model")
    arms={};outside=False
    for key in ("serial","batch"):
        rows=sorted(model["groups"][group][key],key=lambda x:x["p"])
        xs=[r["p"] for r in rows]
        if not xs[0]<=p<=xs[-1] or len(xs)<2:return dict(status="refused",reason="unsupported_prompt")
        ns=[r["n"] for r in rows];outside|=not min(ns)<=n<=max(ns)
        first=[];last=[];start=0
        for i in range(2 if key=="serial" else 1):
            a=local(xs,[r["first"][i] for r in rows],p,rule)
            b=round(median(t for r in rows for t in r["steps"][i])) if rule=="residual" else local(xs,[r["means"][i] for r in rows],p,"first_only" if rule=="neighbors" else rule)
            first.append(start+a);last.append(first[-1]+b*(n-1))
            start=last[-1]+round(median(r["gap"] for r in rows))
        if key=="batch":first*=2;last*=2
        arms[key]=dict(first=first,last=last)
    return dict(status="forecast",rule=rule,source_device=model["identity"][group]["alias"],
                unit="ns",first_ns=first_ns,last_ns=last_ns,output_extrapolated=outside,arms=arms,
                choice=select(arms,first_ns,last_ns))

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="cmd",required=True)
    b=sub.add_parser("build");b.add_argument("archives",nargs="+",type=Path);b.add_argument("--out",required=True,type=Path)
    r=sub.add_parser("select");r.add_argument("model",type=Path);r.add_argument("group")
    r.add_argument("prompt",type=int);r.add_argument("output",type=int)
    r.add_argument("--first-ns",type=int,required=True);r.add_argument("--last-ns",type=int,required=True)
    r.add_argument("--rule",choices=RULES,default="residual")
    a=p.parse_args(argv)
    if a.cmd=="build":
        db=train(a.archives)
        with a.out.open("x") as f:json.dump(db,f)
        z=dict(profiles=list(db["groups"]),sha256=sha(a.out))
    else:z=forecast(json.loads(a.model.read_text()),a.group,a.prompt,a.output,a.first_ns,a.last_ns,a.rule)
    print(json.dumps(z,sort_keys=True))
    return 0
if __name__=="__main__":
    import sys
    raise SystemExit(cli(sys.argv[1:]))
