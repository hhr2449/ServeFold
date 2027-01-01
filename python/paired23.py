"""Run the installed native J1 engine, then open paired device outcomes."""
import argparse,csv,hashlib,json,struct,subprocess
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from j1_23 import BINARY,parameters

RULES=("kv","least","rr","pin")
METHODS={"adapt":"adapt.txt","pooled":"pooled.txt","stage":"tp1.txt"}
FIELDS=("instance","hit_tokens","computed","preemptions","first_ns","finish_ns")

def digest(obj):
    return hashlib.sha256(json.dumps(obj,separators=(",",":"),sort_keys=True).encode()).hexdigest()

def pack(file,rows):
    keys={k:8*i for i,k in enumerate(dict.fromkeys(r[3] for r in rows))}
    n=len(keys)*8
    with file.open("xb") as f:
        f.write(struct.pack("<4siii",b"KVT1",1,n,n)+struct.pack("<i",1)*n+struct.pack("<i",len(rows)))
        for t,p,d,k in rows:
            f.write(struct.pack("<q13i",t,p,d,-1,0,8,*range(keys[k],keys[k]+8)))

def simulate(folder,cases,method,price=None):
    if price is None:price=folder/METHODS[method]
    result={}
    with TemporaryDirectory() as temp:
        for index,(key,c) in enumerate(cases.items()):
            dest=Path(temp)/str(index);dest.mkdir()
            trace=dest/"case.kvt";pack(trace,c["rows"])
            result[key]={}
            for r in RULES:
                cfg=dict(route="kv" if r=="pin" else r,model="tp1-4090",
                         pool=dict(instances=2,pages=c["pages"],batch=12,budget=384),
                         transfer=dict(page_bytes=2359296,ns_per_page=0))
                if r=="pin":cfg["override"]=dict(id=c["cut"],instance=c["target"])
                payload=parameters(cfg,len(c["rows"]))
                subprocess.run([BINARY,trace,dest/r,price],input=payload,text=True,check=True,stdout=subprocess.DEVNULL)
                with (dest/r/"requests.csv").open() as stream:
                    result[key][r]=[[int(z[f]) for f in FIELDS] for z in csv.DictReader(stream)]
    return result

def metrics(c,rows):
    first=[];last=[]
    for (t,*_),(_,_,_,_,a,b) in zip(c["rows"],rows,strict=True):
        first.append(a-t);last.append(b-t)
    missed=sum(a>300000000 or b>900000000 for a,b in zip(first,last))
    return dict(missed=missed,mean_ns=round(mean(last)),paid=sum(r[2] for r in rows),passes=10*missed<=len(rows))

def rank(data,keys):
    return sorted(keys,key=lambda r:(data[r]["missed"],data[r]["mean_ns"],data[r]["paid"],RULES.index(r)))

def contrast(c,arms):
    a,b,z=(arms[k] for k in ("kv","pin","sham"))
    cut=c["cut"]
    groups={"subject":[cut],"others":[i for i in range(len(c["rows"])) if i!=cut],"whole":range(len(c["rows"]))}
    def delta(y,x,g):return round(mean(y["rows"][i][5]-x["rows"][i][5] for i in g))
    return dict(noop=a["tokens"]==z["tokens"] and all(x[:4]==y[:4] for x,y in zip(a["rows"],z["rows"])),
        changed=[i for i,(x,y) in enumerate(zip(a["tokens"],b["tokens"])) if x!=y],
        mean_finish_delta_ns={k:dict(pin=delta(b,a,g),sham=delta(z,a,g)) for k,g in groups.items()})

def _candidate(folder,cases,profile):
    path=Path(profile)/"tp1.txt"
    meta=json.loads((path.parent/"tp1-domain.json").read_bytes())
    base=json.loads((folder/"tp1-domain.json").read_bytes())
    if (meta["profile"]!=hashlib.sha256(path.read_bytes()).hexdigest()
            or meta["parent"]!=base["profile"] or meta["aliases"]!=base["aliases"]
            or meta["stack"]!=base["stack"] or meta["unit"]!="ns"):
        raise ValueError("candidate is not a matching fitclock23 export")
    check=meta.get("input_review",{})
    if check.get("differences") or check.get("frames",meta["development_csv"])!=meta["development_csv"]:
        raise ValueError("candidate training review mismatch")
    observed=check.get("declared_pages")
    report=dict(retrospective=True,profile=meta["profile"],training=meta["development_csv"],
          environment=check.get("environment","unverified"),declared_pages=observed,
          outside_training_pages=None if observed is None else [k for k,v in cases.items() if v["pages"] not in observed],
          pure=[m["pure"] for m in meta["calibration"]])
    return path,report

def study(folder,group,candidate=None):
    folder=Path(folder)
    lock=json.loads((folder/"paired.json").read_bytes())[group];cases=lock["cases"]
    predictions={}
    if candidate is None:
        for m,expected in lock["forecasts"].items():
            z=simulate(folder,cases,m)
            if digest(z)!=expected:raise ValueError(f"{m} paths differ from C06 frozen trial")
            predictions[m]=z
    else:
        price,candidate_info=_candidate(folder,cases,candidate)
        predictions["candidate"]=simulate(folder,cases,"candidate",price)
        candidate_info["forecast"]=digest(predictions["candidate"])
        candidate_info["same_forecast"]=[k for k,h in lock["forecasts"].items() if h==candidate_info["forecast"]]
    obs=json.loads((folder/"paired-results.json").read_bytes())[group]
    if digest(obs)!=lock["measured"]:raise ValueError("device outcomes changed")
    report={};scores={}
    for k,c in cases.items():
        arms=obs[k];real={r:metrics(c,arms[r]["rows"]) for r in RULES}
        best=rank(real,RULES)[0]
        truth=best if real[best]["passes"] else None
        plans={}
        for m,v in predictions.items():
            p={r:metrics(c,v[k][r]) for r in RULES}
            order=rank(p,RULES);plans[m]=(order,p[order[0]]["passes"])
        for r in RULES:
            plans["fixed-"+r]=([r]+[x for x in lock["fixed"] if x!=r],True)
        picks={}
        for m,(order,approved) in plans.items():
            picks[m]=[]
            for n in range(3):
                checked=order[:n]
                chosen=rank(real,checked)[0] if n else order[0]
                allow=real[chosen]["passes"] if n else approved
                take=chosen if allow else None
                s=scores.setdefault(m+"/"+str(n),dict(best=0,deploy=0,unsafe=0,miss=0,extra_fail=0,
                       equal_fail=0,regret_sum_ns=0,checked_wall_ns=0))
                s["best"]+=chosen==best;s["deploy"]+=take==truth
                s["unsafe"]+=allow and not real[chosen]["passes"]
                s["miss"]+=take is None and truth is not None
                s["checked_wall_ns"]+=sum(arms[r]["wall"] for r in checked)
                extra=real[chosen]["missed"]-real[best]["missed"]
                s["extra_fail"]+=extra
                if not extra:
                    s["equal_fail"]+=1
                    s["regret_sum_ns"]+=real[chosen]["mean_ns"]-real[best]["mean_ns"]
                picks[m].append(dict(rank=chosen,deploy=take))
        report[k]=dict(actual=real,winner=best,deploy=truth,proposals=picks)
        if candidate is not None:
            report[k]["estimated"]={r:metrics(c,v) for r,v in predictions["candidate"][k].items()}
        if "sham" in arms:report[k]["contrast"]=contrast(c,arms)
    result=dict(group=group,count=len(cases),summary=scores,windows=report)
    if candidate is not None:result["candidate"]=candidate_info
    return result

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("root",type=Path)
    p.add_argument("--group",choices=("contrast","holdout"),default="contrast")
    p.add_argument("--candidate",type=Path,help="retrospective comparison using a fitclock23 output directory")
    a=p.parse_args(argv)
    print(json.dumps(study(a.root,a.group,a.candidate)))
    return 0

if __name__=="__main__":raise SystemExit(cli(__import__("sys").argv[1:]))
