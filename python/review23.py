"""Offline reconstruction of paired KV delivery, D service, and shortlist decisions."""
import argparse,csv,hashlib,json
from itertools import combinations
from pathlib import Path
from queue23 import RULES,select,metrics,choose
from risk23 import sensitivity

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def read_events(rows,case):
    if sorted(rows)!=[0,1,2]:raise ValueError("expected three requests")
    arrival=case["lag"]+[case["local_at"]]
    order=sorted(rows,key=lambda i:rows[i]["start"])
    free=0
    for i in order:
        e=rows[i]
        seq=[arrival[i]]
        if i<2:seq.extend([e["sent"],e["received"]])
        if e["wait"]!=e["start"]-seq[-1] or e["start"]<free:raise ValueError("invalid wait or overlap on D")
        seq.append(e["start"])
        if i<2:seq.extend(e[f] for f in ("verified","published","registered"))
        seq.extend(e[f] for f in ("first","finish","released"))
        if seq!=sorted(seq):raise ValueError("reversed timeline")
        free=e["released"]
    return order,metrics(case,[rows[i] for i in range(3)])

def review(root):
    root=Path(root)
    fixture=json.loads((root/"holdout.json").read_bytes())
    windows=fixture["windows"]
    model=json.loads((root/"current.json").read_bytes())
    # Forecast every arm before reading the independent outcomes.
    predicted={k:{m:select(model,c,m) for m in ("staged","flat","barrier")} for k,c in windows.items()}
    stress={k:sensitivity(model,c) for k,c in windows.items()}
    if digest(predicted)!=fixture["predictions"] or digest(stress)!=fixture["sensitivity"]:
        raise ValueError("profile or policy no longer reproduces the frozen proposals")
    with (root/"observed.csv").open(newline="",encoding="utf8") as f:rows=list(csv.DictReader(f))
    if digest(rows)!=fixture["observations"]:raise ValueError("measurement rows changed")
    by={k:{r:{} for r in RULES} for k in windows};outputs={}
    for row in rows:
        k,r,i=row.pop("window"),row.pop("rule"),int(row.pop("id"))
        if i in by[k][r]:raise ValueError("duplicate outcome")
        outputs.setdefault((k,i),set()).add(row.pop("tokens_sha256"))
        by[k][r][i]={field:int(v) for field,v in row.items() if v}
    report={};scores={}
    for k,c in windows.items():
        p=predicted[k];order={};actual={}
        for r in RULES:order[r],actual[r]=read_events(by[k][r],c)
        truth=choose(actual);win=truth["rank"]
        proposed={m:(v["rank"],v["deploy"]) for m,v in p.items()}
        proposed.update({"fixed-"+r:(r,r) for r in RULES})
        proposed["reject"]=p["staged"]["rank"],None
        guard=stress[k]["robust"]
        proposed["guard"]=guard or p["staged"]["rank"],guard
        shortlist=sorted(RULES,key=lambda r:(len(p["staged"]["arms"][r]["bad"]),p["staged"]["arms"][r]["priority"]))
        for n in (1,2):
            z=choose({r:actual[r] for r in shortlist[:n]})
            proposed["check"+str(n)]=z["rank"],z["deploy"]
        for m,(pick,take) in proposed.items():
            x=scores.setdefault(m,dict(rank=0,deploy=0,same_order=0,unsafe=0,miss=0))
            x["rank"]+=pick==win
            x["deploy"]+=take==truth["deploy"]
            x["same_order"]+=order[pick]==order[win]
            x["unsafe"]+=int(take is not None and bool(actual[take]["bad"]))
            x["miss"]+=int(take is None and truth["deploy"] is not None)
        drift=[abs(actual[r]["priority"]-actual[s]["priority"]) for r,s in combinations(RULES,2) if order[r]==order[s]]
        report[k]=dict(proposals=proposed,actual=truth,sequence=order,per_arm=actual,same_order_spread_ns=drift)
    return dict(target=model["target"],n_windows=len(windows),n_requests=len(rows),
                changed_outputs=sum(len(z)>1 for z in outputs.values()),scores=scores,windows=report)

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("root",type=Path,help="installed examples/f23 directory")
    a=p.parse_args(argv)
    print(json.dumps(review(a.root)))
    return 0

if __name__=="__main__":raise SystemExit(cli(__import__("sys").argv[1:]))
