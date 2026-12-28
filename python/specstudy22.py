"""Replay a held-out n-gram decision from deployable inputs and a separately bound label file."""
from pathlib import Path
import argparse,json,hashlib
from specprice22 import estimate
from verify22 import audit
from ngram22 import propose,explain

def key(job):
    data={k:job[k] for k in ("target","family","pages","rows")}
    return hashlib.sha256(json.dumps(data,separators=(",",":"),sort_keys=True).encode()).hexdigest()

def forecast(model,job,method):
    z=estimate(model,job,method)
    if z["status"]=="refused":return z
    return dict(z,task=key(job),ttft=job["ttft_ns"],e2e=job["e2e_ns"])

def judge(pred,labels):
    if pred["status"]=="refused":return pred
    case=labels["cases"].get(pred["task"])
    if not case:return dict(status="refused",reason="no_matching_capture")
    if pred["archive"]!=labels["training"]:return dict(status="refused",reason="different_calibration")
    job=case["task"];rows=job["rows"]
    if key(job)!=pred["task"]:raise ValueError("mismatched inputs")
    actual={}
    for width,w in case["runs"].items():
        lines=audit(w,job)
        content=[r["ids"][:] for r in rows]
        for step in w["frames"]:
            for r in step["grants"]:
                i=r["id"]
                expected=propose(content[i],int(width)) if r["out_before"] else []
                if expected!=r["draft"]:raise ValueError(("proposal",i,step["index"]))
                explain(r)
                content[i]+=r["emitted"]
        good=[i for i,t in enumerate(w["times"]) if t[0]-w["base"]<=pred["ttft"] and t[-1]-w["base"]<=pred["e2e"]]
        paid={k:sum(r[k] for r in lines) for k in ("paid_positions","accepted_raw","rejected","trimmed","bonus_raw","bonus_sent","sent")}
        actual[width]=dict(elapsed=w["frames"][-1]["end"]-w["base"],steps=len(w["frames"]),good=good,
                          passes=len(good)*10>=9*len(rows),bill=paid)
    best=min(actual,key=lambda w:(-len(actual[w]["good"]),actual[w]["elapsed"],int(w)))
    truth=best if actual[best]["passes"] else None
    choice=pred["choice"]
    a,b=[case["runs"][w]["outputs"] for w in ("0","3")]
    diff=[dict(id=i,at=next(j for j,(s,t) in enumerate(zip(x,y,strict=True)) if s!=t))
          for i,(x,y) in enumerate(zip(a,b,strict=True)) if x!=y]
    return dict(status="measured",task=case["name"],capture=labels["capture"],actual=actual,truth=truth,
        choice=choice,correct=choice==truth,unsafe=choice is not None and not actual[choice]["passes"],
        miss=choice is None and truth is not None,first_output_differences=diff)

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    action=p.add_subparsers(dest="action",required=True)
    q=action.add_parser("select");q.add_argument("model",type=Path);q.add_argument("job",type=Path)
    q.add_argument("--method",default="content");q.add_argument("--out",type=Path,required=True)
    q=action.add_parser("judge");q.add_argument("prediction",type=Path);q.add_argument("labels",type=Path)
    a=p.parse_args(argv)
    if a.action=="select":
        z=forecast(json.loads(a.model.read_text()),json.loads(a.job.read_text()),a.method)
        with a.out.open("x") as f:json.dump(z,f)
    else:z=judge(json.loads(a.prediction.read_text()),json.loads(a.labels.read_text()))
    print(json.dumps(z))
    return 0
if __name__=="__main__":raise SystemExit(cli(__import__("sys").argv[1:]))
