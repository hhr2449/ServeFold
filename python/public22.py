"""Read local InferenceX AgentX history exports without network access. Aggregate measurements only."""
import argparse
import csv
import hashlib
import json
from math import isfinite
from pathlib import Path
from urllib.parse import urlsplit

SCHEMA="ServeFold.public22/1"
METRICS=("output_tput_tps","p90_ttft","p90_e2el")
IDENTITY=("id","date","run_url","model","hardware","framework","precision","spec_method",
          "disagg","is_multinode","prefill_tp","prefill_ep","decode_tp","decode_ep",
          "prefill_dp_attention","decode_dp_attention","prefill_num_workers","decode_num_workers",
          "num_prefill_gpu","num_decode_gpu","offload_mode","conc","image","recipe_fingerprint",
          "kv_offloading","kv_offload_backend","kv_cache_pool_tokens")

def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def build(files):
    rows={};sources=[];excluded=[]
    for path in files:
        sha=digest(path)
        sources.append(dict(name=Path(path).name,sha256=sha))
        with Path(path).open(encoding="utf-8-sig",newline="") as stream:
            for item in csv.DictReader(stream):
                row={k:item[k] for k in IDENTITY}
                key=row["id"]
                if key in rows:raise ValueError("duplicate row id "+key)
                if not row["run_url"]:
                    excluded.append(dict(id=key,reason="missing_run"));continue
                parts=urlsplit(row["run_url"]).path.strip("/").split("/")
                if len(parts)<3 or parts[-2]!="attempts" or not parts[-3].isdecimal():
                    excluded.append(dict(id=key,reason="unidentified_job"));continue
                row.update(job=parts[-3],attempt=parts[-1],conc=int(item["conc"]),source=sha)
                for k in (*METRICS,"duration_seconds"):
                    v=float(item[k])
                    if not isfinite(v) or v<=0:raise ValueError("nonpositive or nonfinite "+k+" in "+key)
                    row[k]=v
                rows[key]=row
    return dict(schema=SCHEMA,unit=dict(latency="s",throughput="output_tokens/s"),scope="job aggregates",
                sources=sources,excluded=excluded,rows=rows)

def query(db,*,job,model,hardware,framework,conc,offload_mode,recipe_fingerprint=None,attempt=None):
    if db["schema"]!=SCHEMA:raise ValueError("unknown public schema")
    spec=dict(job=job,model=model,hardware=hardware,framework=framework,conc=conc,
              offload_mode=offload_mode,recipe_fingerprint=recipe_fingerprint,attempt=attempt)
    rows=[r for r in db["rows"].values() if all(v is None or r[k]==v for k,v in spec.items())]
    if len(rows)!=1:
        return dict(status="refused",reason="ambiguous_recipe" if rows else "unmeasured_cell",
                    candidates=[r["id"] for r in rows])
    return dict(status="observed",scope=db["scope"],unit=db["unit"],row=rows[0])

def select(db,ids,ttft,e2e):
    if db["schema"]!=SCHEMA:raise ValueError("unknown public schema")
    if not all(isfinite(v) and v>=0 for v in (ttft,e2e)):raise ValueError("invalid deadline")
    if not ids or any(k not in db["rows"] for k in ids):return dict(status="refused",reason="missing_candidate")
    candidates=[db["rows"][k] for k in ids]
    match=("run_url","model","hardware","framework","image","precision","spec_method","disagg","is_multinode")
    if len({tuple(r[k] for k in match) for r in candidates})!=1:
        return dict(status="refused",reason="different_experiments")
    feasible=[r for r in candidates if r["p90_ttft"]<=ttft and r["p90_e2el"]<=e2e]
    if not feasible:return dict(status="infeasible",candidates=ids)
    best=min(feasible,key=lambda r:(-r["output_tput_tps"],r["p90_ttft"],r["id"]))
    return dict(status="observed",scope=db["scope"],unit=db["unit"],winner=best,
                feasible=[r["id"] for r in feasible])

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="action",required=True)
    make=sub.add_parser("build")
    make.add_argument("inputs",nargs="+",type=Path);make.add_argument("--out",type=Path,required=True)
    q=sub.add_parser("query")
    q.add_argument("db",type=Path)
    for k in ("job","model","hardware","framework","offload_mode","conc"):
        q.add_argument(k,type=int if k=="conc" else str)
    q.add_argument("--recipe");q.add_argument("--attempt")
    s=sub.add_parser("select")
    s.add_argument("db",type=Path);s.add_argument("ids",nargs="+")
    s.add_argument("--ttft-s",type=float,required=True);s.add_argument("--e2e-s",type=float,required=True)
    a=p.parse_args(argv)
    if a.action=="build":
        db=build(a.inputs)
        with a.out.open("x",encoding="utf-8") as f:json.dump(db,f,separators=(",",":"))
        result=dict(rows=len(db["rows"]),excluded=len(db["excluded"]),sources=db["sources"],sha256=digest(a.out))
    else:
        db=json.loads(a.db.read_text(encoding="utf-8"))
        if a.action=="query":
            result=query(db,job=a.job,model=a.model,hardware=a.hardware,framework=a.framework,conc=a.conc,
                         offload_mode=a.offload_mode,recipe_fingerprint=a.recipe,attempt=a.attempt)
        else:result=select(db,a.ids,a.ttft_s,a.e2e_s)
    print(json.dumps(result,sort_keys=True))
    return 0

if __name__=="__main__":
    import sys
    raise SystemExit(cli(sys.argv[1:]))
