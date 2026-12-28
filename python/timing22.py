"""Import offline paired-generator costs and select a deployment under a first-response bound."""
import argparse
import hashlib
import json
import tarfile
from pathlib import Path
from statistics import mean

SCHEMA="ServeFold.generators/1"

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def read(path):
    with tarfile.open(path) as archive:
        fields={}
        for entry in archive:
            if entry.isfile() and entry.name.endswith(".json"):
                k=Path(entry.name).stem
                if k in fields:raise ValueError("duplicate record")
                fields[k]=json.load(archive.extractfile(entry))
    return fields

def observations(row):
    turns=row["turns"]
    if [len(x["times"]) for x in turns] != {"batch":[2],"serial":[1,1]}[row["arm"]]:
        raise ValueError("batch geometry")
    first=[];last=[];ids=[]
    for part in turns:
        if len(part["ids"])!=len(part["times"]):raise ValueError("missing response")
        for ticks,tokens in zip(part["times"],part["ids"]):
            if (len(ticks)!=row["n"] or len(tokens)!=row["n"] or ticks!=sorted(ticks)
                    or not part["start"]<ticks[0]<=ticks[-1]<=part["end"]):
                raise ValueError("incomplete sequence")
            start=turns[0]["start"]
            first.append(ticks[0]-start);last.append(ticks[-1]-start);ids.append(tokens)
    return dict(first=first,last=last,ids=ids)

def calibrate(path):
    d=read(path)
    done=d.pop("done")
    if done["phase"]!="fit":raise ValueError("need calibration only")
    groups={}
    for k,v in d.items():
        m=v["meta"]
        if not m["uuid_match"] or m["alias"]!=done["alias"] or m["device_count"]!=1:
            raise ValueError("device mapping")
        if k!=v["engine"]+"-"+v["size"]:raise ValueError("model name")
        cells={}
        for r in v["rows"]:
            observations(r)
            n=r["n"]
            if n<2:raise ValueError("need a decode interval")
            t=r["turns"]
            first=[z["times"][0][0]-z["start"] for z in t]
            decode=[(z["times"][0][-1]-z["times"][0][0])/(n-1) for z in t]
            series=cells.setdefault(r["arm"],[])
            if any(x["p"]==r["p"] for x in series):raise ValueError("duplicate calibration cell")
            series.append(dict(p=r["p"],n=n,first=round(mean(first)),decode=round(mean(decode)),
                               gap=t[1]["start"]-t[0]["times"][0][-1] if len(t)==2 else 0))
        groups[k]=dict(cells=cells,engine=v["engine"],size=v["size"],identity=m)
    return dict(schema=SCHEMA,unit="ns",device=done["alias"],source=sha(path),program=done["source"],groups=groups)

def predict(model,group,device,p,n,nearest=False):
    if model["schema"]!=SCHEMA or model["unit"]!="ns" or min(p,n)<1:raise ValueError("invalid request")
    if device!=model["device"] or group not in model["groups"]:
        return dict(status="refused",reason="unmeasured_target")
    table=model["groups"][group]
    result={};support={}
    for arm in ("batch","serial"):
        rows=sorted(table["cells"][arm],key=lambda r:r["p"])
        if p<rows[0]["p"] or p>rows[-1]["p"]:
            return dict(status="refused",reason="unmeasured_length")
        lo=max((r for r in rows if r["p"]<=p),key=lambda r:r["p"])
        hi=min((r for r in rows if r["p"]>=p),key=lambda r:r["p"])
        if nearest:
            lo=hi=min((lo,hi),key=lambda r:abs(p-r["p"]))
        support[arm]=[[s["p"],s["n"]] for s in ([lo] if lo==hi else [lo,hi])]
        def interp(k):
            if lo==hi:return lo[k]
            return round(lo[k]+(hi[k]-lo[k])*(p-lo["p"])/(hi["p"]-lo["p"]))
        first=interp("first")
        last=first+(n-1)*interp("decode")
        offset=last+interp("gap") if arm=="serial" else 0
        result[arm]=dict(first=[first,first+offset],last=[last,last+offset])
    return dict(status="prediction",unit="ns",source=model["source"],group=group,
                prompt=p,outputs=n,support=support,arms=result)

def choose(arms,deadline_ns):
    allowed=[a for a in ("batch","serial") if deadline_ns is None or arms[a]["first"][0]<=deadline_ns]
    return min(allowed,key=lambda a:max(arms[a]["last"])) if allowed else None

def cli(argv):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    fit=sub.add_parser("build")
    fit.add_argument("capture",type=Path);fit.add_argument("model",type=Path)
    get=sub.add_parser("select")
    get.add_argument("model",type=Path);get.add_argument("group");get.add_argument("device")
    get.add_argument("prompt",type=int);get.add_argument("outputs",type=int)
    get.add_argument("--first-ns",type=int)
    a=parser.parse_args(argv)
    if a.command=="build":
        model=calibrate(a.capture)
        with a.model.open("x",encoding="utf-8") as f:json.dump(model,f)
        result=dict(sha256=sha(a.model),groups=list(model["groups"]),device=model["device"])
    else:
        result=predict(json.loads(a.model.read_text(encoding="utf-8")),a.group,a.device,a.prompt,a.outputs)
        if result["status"]=="prediction":
            result["first_ns"]=a.first_ns
            result["choice"]=choose(result["arms"],a.first_ns)
    print(json.dumps(result,sort_keys=True))
    return 0

if __name__=="__main__":
    import sys
    raise SystemExit(cli(sys.argv[1:]))
