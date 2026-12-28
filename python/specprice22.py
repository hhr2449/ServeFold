"""Greedy Qwen3 n-gram decisions from known prompt content and output limits."""
import argparse,json,math
from collections import defaultdict
from pathlib import Path
from statistics import median
from verify22 import audit,load
from timing22 import sha
SCHEMA="ServeFold.specprice22/1"

def feature(ids):
    # Detect a periodic suffix and whether its earliest prior match contradicts it.
    for n in range(1,5):
        if ids[-n:]*2!=ids[-2*n:]:continue
        first=next((i for i in range(len(ids)-3) if ids[i:i+3]==ids[-3:]),None)
        if first is None:return "other"
        if ids[first+3]!=ids[-n]:return "conflict"
        return "run" if n==1 else "cycle"
    return "other"

def build(archive,tasks):
    t,d=load(archive,tasks)
    if set(t["widths"])!={0,3}:raise ValueError("need ngram3 and ordinary decoding")
    for k,v in d["meta0"]["cfg"].items():
        if v!=d["meta3"]["cfg"][k]:raise ValueError("different generation contract")
    if not all(name.startswith(("fit","solo")) for name in t["cases"]):raise ValueError("not a calibration cohort")
    modes={}
    for width in (0,3):
        pre=defaultdict(list);post=defaultdict(list);by_type=defaultdict(list)
        for name,c in t["cases"].items():
            w=d[f"{name}-w{width}"]
            audit(w,c)
            last=w["base"]
            for f in w["frames"]:
                rows=f["grants"];elapsed=f["end"]-last;last=f["end"]
                if any(r["out_before"]==0 for r in rows):
                    if f["index"]==0:pre[sum(r["width"] for r in rows)].append(elapsed)
                    continue
                post[len(rows),sum(len(r["draft"]) for r in rows)].append(elapsed)
                for r in rows:
                    literal=c["rows"][r["id"]]
                    if r["out_before"]+4>literal["n"]:continue
                    sample=(len(r["emitted"]),len(r["draft"]))
                    by_type["fixed"].append(sample)
                    by_type[feature(literal["ids"])].append(sample)
        modes[str(width)]=dict(pre=[[k,round(median(v))] for k,v in sorted(pre.items())],
             step=[[*k,round(median(v))] for k,v in sorted(post.items())],
             progress={k:[sum(v[i] for v in vv)/len(vv) for i in (0,1)] for k,vv in by_type.items()},
             engine=d["meta"+str(width)])
    return dict(schema=SCHEMA,archive=sha(archive),inputs=sha(tasks),unit="ns",modes=modes,
                target=d["meta0"]["alias"],family="Qwen3-8B-BF16-vLLM0.31.0-TP1")

def estimate(model,job,method="content"):
    if model["schema"]!=SCHEMA or method not in ("content","fixed","flat_cost"):raise ValueError("invalid model")
    if job["target"]!=model["target"] or job["family"]!=model["family"]:return dict(status="refused",reason="unknown_target")
    rows=job["rows"]
    if not rows or len(rows)>8 or any(r["step"] or len(r["ids"])<14 or r["n"]<1 for r in rows):
        return dict(status="refused",reason="single_cohort_only")
    tokens=sum(len(r["ids"]) for r in rows)
    if tokens>384 or any(len(r["ids"])+r["n"]>2048 for r in rows):
        return dict(status="refused",reason="chunked_or_long_context")
    if len({tuple(r["ids"][:16]) for r in rows})!=len(rows):
        return dict(status="refused",reason="shared_prefix")
    if not sum((len(r["ids"])+r["n"]+18)//16 for r in rows)<=job["pages"]<=288:
        return dict(status="refused",reason="page_pressure")
    first_ns,last_ns=job["ttft_ns"],job["e2e_ns"]
    arms={}
    for w,m in model["modes"].items():
        first=min(m["pre"],key=lambda z:abs(tokens-z[0]))[1]
        rates=[m["progress"]["fixed" if method=="fixed" else feature(r["ids"])] for r in rows]
        rounds=[math.ceil((r["n"]-1)/s[0]) for r,s in zip(rows,rates)]
        ends=[first]*len(rows);time=first
        for j in range(max(rounds)):
            live=[i for i,n in enumerate(rounds) if n>j]
            proposals=sum(rates[i][1] for i in live)
            _,_,ns=min(m["step"],key=lambda z:(abs(z[0]-len(live)),abs(z[1]-proposals)))
            if method=="flat_cost":ns=round(median(z[2] for z in model["modes"]["0"]["step"]))
            time+=ns
            for i in live:ends[i]=time
        good=sum(first<=first_ns and t<=last_ns for t in ends)
        arms[w]=dict(first=first,ends=ends,elapsed=time,good=good,passes=good*10>=9*len(rows),rounds=rounds)
    best=min(arms,key=lambda w:(-arms[w]["good"],arms[w]["elapsed"],int(w)))
    return dict(status="forecast",arms=arms,fastest=min(arms,key=lambda w:arms[w]["elapsed"]),
                preferred=best,choice=best if arms[best]["passes"] else None,method=method,
                extrapolated=any(r["n"]>19 for r in rows),archive=model["archive"])

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="action",required=True)
    b=sub.add_parser("build")
    for key in ("archive","tasks","output"):b.add_argument(key,type=Path)
    r=sub.add_parser("select");r.add_argument("model",type=Path);r.add_argument("task",type=Path)
    r.add_argument("--method",default="content")
    a=p.parse_args(argv)
    if a.action=="build":
        z=build(a.archive,a.tasks)
        with a.output.open("x") as f:json.dump(z,f)
        print(sha(a.output))
    else:print(json.dumps(estimate(json.loads(a.model.read_text()),json.loads(a.task.read_text()),a.method)))
    return 0
if __name__=="__main__":raise SystemExit(cli(__import__("sys").argv[1:]))
