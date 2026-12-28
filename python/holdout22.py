"""Re-score sealed latency forecasts at a user-specified service objective, offline."""
import argparse
import hashlib
import json
from pathlib import Path

SCHEMA="ServeFold.holdout/1"
RULES=("fastest","p90","joint")

def measure(rows,t,e):
    n=len(rows)
    if not n or any(len(r)!=2 or not 0<=r[0]<=r[1] for r in rows):
        raise ValueError("need ordered TTFT and E2E pairs")
    i=(9*n-1)//10
    a=sorted(x for x,y in rows)[i]
    b=sorted(y for x,y in rows)[i]
    failed=sum(x>t or y>e for x,y in rows)
    return dict(ttft90=a,e2e90=b,n=n,failed=failed,fastest=True,p90=a<=t and b<=e,joint=10*failed<=n)

def pick(costs,kind,rule):
    allowed=[k for k,v in costs.items() if v[rule]]
    if not allowed:return None
    if kind=="pages" and rule!="fastest":return min(allowed,key=int)
    def order(k):
        tie=("rr","least","kv").index(k) if kind=="policy" else int(k)
        return costs[k]["e2e90"],tie
    return min(allowed,key=order)

def compare(case,method,rule,t,e):
    kind=case["kind"]
    if kind not in ("policy","pages") or rule not in RULES:raise ValueError("unknown objective")
    estimates=case["forecasts"][method]
    predicted={p:measure(rows,t,e) for p,rows in estimates.items()}
    choice=pick(predicted,kind,rule)
    actual={p:measure(rows,t,e) for p,rows in case["actual"].items()}
    if set(predicted)!=set(actual) or len({r["n"] for r in [*predicted.values(),*actual.values()]})!=1:
        raise ValueError("unpaired candidates")
    best=pick(actual,kind,rule)
    unsafe=choice is not None and not actual[choice][rule]
    miss=choice is None and best is not None
    eligible=choice is not None and not unsafe
    pages=kind=="pages" and rule!="fastest"
    return dict(choice=choice,best=best,correct=choice==best,unsafe=unsafe,miss=miss,
                both_infeasible=choice is None and best is None,
                extra_pages=int(choice)-int(best) if eligible and pages else None,
                regret_ns=actual[choice]["e2e90"]-actual[best]["e2e90"] if eligible and not pages else None,
                predicted=predicted,actual=actual)

def evaluate(db,*,suite=None,method=None,rule="p90",ttft_ns=900000000,e2e_ns=1400000000):
    if db["schema"]!=SCHEMA or db["unit"]!="ns" or min(ttft_ns,e2e_ns)<0:
        raise ValueError("invalid manifest or bounds")
    rows=[];totals=[]
    for name in [suite] if suite else db["suites"]:
        d=db["suites"][name]
        model=method or d["primary"]
        results=[]
        for task,data in d["groups"].items():
            item=compare(data,model,rule,ttft_ns,e2e_ns)
            results.append(dict(suite=name,task=task,method=model,**item))
        rows.extend(results)
        totals.append(dict(suite=name,method=model,groups=len(results),seal=d["seal"],capture=d["capture"],
                      **{k:sum(r[k] or 0 for r in results) for k in
                         ("correct","unsafe","miss","both_infeasible","extra_pages","regret_ns")}))
    return dict(rule=rule,ttft_ns=ttft_ns,e2e_ns=e2e_ns,summary=totals,groups=rows)

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest",type=Path)
    p.add_argument("--suite");p.add_argument("--method");p.add_argument("--out",type=Path)
    p.add_argument("--rule",choices=RULES,default="p90")
    p.add_argument("--ttft-ns",type=int,default=900000000)
    p.add_argument("--e2e-ns",type=int,default=1400000000)
    a=p.parse_args(argv)
    raw=a.manifest.read_bytes()
    result=evaluate(json.loads(raw),suite=a.suite,method=a.method,rule=a.rule,ttft_ns=a.ttft_ns,e2e_ns=a.e2e_ns)
    result["manifest_sha256"]=hashlib.sha256(raw).hexdigest()
    if a.out:
        with a.out.open("x",encoding="utf-8") as f:json.dump(result,f,indent=2)
        del result["groups"]
    print(json.dumps(result,sort_keys=True))
    return 0

if __name__=="__main__":
    import sys
    raise SystemExit(cli(sys.argv[1:]))
