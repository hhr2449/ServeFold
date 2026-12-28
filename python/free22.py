"""Build a portable TP1 step profile and run unconstrained arrival replay on a page grid."""
from collections import defaultdict
from pathlib import Path
from statistics import median
import argparse
import csv
import json
import struct
import subprocess
import tempfile

from device22 import digest, export, interpolate, midpoint, read_capture, shape

SCHEMA="ServeFold.free22/1"
MODES=("residual","nearest","width","legacy")

def samples(run):
    """Inter-step overhead excludes time without outstanding work."""
    last=run["base"]
    pending=0
    by_round=defaultdict(list)
    done={}
    for i,r in run["records"].items():
        by_round[r["round"]].append(run["base"]+run["rows"][int(i)][0])
        done[int(i)]=r["response"][-1]
    for j,f in enumerate(run["frames"]):
        tick=last if pending>last else max(last,min(by_round.get(j,[last])))
        if f["start"]<tick or f["end"]<=f["start"]:raise ValueError("invalid timing")
        yield (*shape(f),f["end"]-tick)
        last=f["end"]
        pending=max(pending,*(done[i] for i,*_ in f["batch"]))

def calibrate(prior,capture,label,mode="residual"):
    if mode not in MODES:raise ValueError("unknown cost mode")
    d=read_capture(capture)
    if d["done"]["phase"]!="transfer":raise ValueError("need the designated single-worker adaptation series")
    m=d["meta"];cfg=m["cfg"]
    if not m["uuid_match"] or m["device_count"]!=1 or m["alias"]!=d["done"]["alias"]:
        raise ValueError("unverified worker")
    if prior["schema"]!="ServeFold.device22/1" or any(prior["engine"][k]!=m[k] for k in ("cfg","torch","vllm")):
        raise ValueError("different calibration stack")
    if (cfg["max_num_seqs"],cfg["max_num_batched_tokens"],cfg["block_size"])!=(12,384,16):
        raise ValueError("need B12 Q384 P16")
    flat=[s for k,v in d.items() if "frames" in v and "warm" not in k for s in samples(v)]
    dec=defaultdict(list);pre=defaultdict(list);pure=defaultdict(list);mix=defaultdict(list)
    for t,b,c,a,ns in flat:
        if t==b:dec[t].append(ns)
        else:
            pre[t].append(ns)
            (mix if b else pure)[t].append(ns)
    fixed=prior["fixed_ns"][:];delta=prior["decode_ns"][:]
    measured={t:midpoint(v) for t,v in pre.items()}
    # Shared token buckets already contain concurrent decode work. Recover
    # pure decode totals in fixed[1..B] before removing the second charge.
    if mode!="legacy":
        for b in range(1,13):fixed[b]+=delta[b]
        delta=[0]*65
    if mode in ("nearest","residual"):
        decode={b:midpoint(v) for b,v in dec.items()}
        for b in range(1,13):
            fixed[b]=decode[min(decode,key=lambda j:(abs(j-b),j))] if mode=="nearest" else interpolate(decode,b)
        if mode=="nearest":
            for t in range(13,385):fixed[t]=measured[min(measured,key=lambda j:(abs(j-t),j))]
        else:
            # Shrink sparse length residuals toward their 32-token neighborhood.
            # A full Q384 step is common in both cold and mixed traffic.
            buckets=defaultdict(list)
            for t,vals in pre.items():
                if t>12:buckets[(t-1)//32].extend(v-fixed[t] for v in vals)
            grid={k:midpoint(v) for k,v in buckets.items()}
            for t in range(13,385):
                center=interpolate(grid,(t-1)//32)
                n=len(pre.get(t,()))
                residual=measured[t]-fixed[t] if n else 0
                fixed[t]=max(1,fixed[t]+round((n*residual+8*center)/(n+8)))
    return dict(schema=SCHEMA,unit="ns",device=label,alias=m["alias"],mode=mode,
        engine={k:m[k] for k in ("cfg","torch","vllm","kv_layout")},training=digest(capture),
        prior=prior["profile_sha256"],steps=len(flat),mixed_steps=sum(map(len,mix.values())),
        prefill_steps=sum(map(len,pure.values())),profile_scope="predictive, not exact",
        domains=dict(page_min=min(v["pages"] for v in d.values() if "pages" in v),
                     page_max=m["usable"],decode_max=max(dec),
                     token_widths=sorted({(t,b) for t,b,_,_,_ in flat})),
        fixed_ns=fixed,decode_ns=delta)

def build(prior,capture,dest,device,mode):
    model=calibrate(json.loads(Path(prior).read_text()),capture,device,mode)
    dest=Path(dest);dest.mkdir()
    export(model,dest/"step.bin")
    model["binary"]=digest(dest/"step.bin")
    with (dest/"model.json").open("x") as f:json.dump(model,f,separators=(",",":"))
    return model

def pack(path,rows):
    with path.open("xb") as f:
        f.write(struct.pack("<4siiii",b"KVT1",1,0,0,len(rows)))
        for t,p,n,key in rows:f.write(struct.pack("<qiiiii",t,p,n,-1,0,0))

def domain(model,device,rows,caps):
    if model["schema"]!=SCHEMA or model["unit"]!="ns":raise ValueError("invalid profile")
    if model["device"]!=device:return "different_target"
    if not rows or not caps:raise ValueError("empty task or grid")
    if min(caps)<model["domains"]["page_min"] or max(caps)>model["domains"]["page_max"]:return "unmeasured_pages"
    prev=0
    for t,p,n,key in rows:
        if t<prev or min(p,n)<1:raise ValueError("invalid arrival or length")
        if key!=-1:return "shared_prefix"
        if p+n>model["engine"]["cfg"]["max_model_len"]:return "long_context"
        prev=t
    return None

def simulate(binary,clock,inp,folder,cap):
    stem=folder/str(cap)
    command=[binary,inp,stem,cap,1,1,12,384,1,1,1,2**63-1,2**63-1,clock]
    run=subprocess.run([str(a) for a in command],capture_output=True,text=True)
    if run.returncode:raise RuntimeError(run.stderr[-1200:])
    with Path(f"{stem}.{cap}.1.csv").open() as f:
        reader=csv.reader(f);next(reader)
        records={int(i):list(map(int,r)) for i,*r in reader}
    return [records[i] for i in range(len(records))],run.stdout

def score(records,ttft,e2e):
    t=[x[2]-x[0] for x in records];e=[x[3]-x[0] for x in records]
    err=sum(a>ttft or b>e2e for a,b in zip(t,e))
    j=(len(t)*9-1)//10
    return dict(ttft90=sorted(t)[j],e2e90=sorted(e)[j],failed=err,
                joint=10*err<=len(t),p90=sorted(t)[j]<=ttft and sorted(e)[j]<=e2e)

def choose(candidates,rule="joint"):
    opts=[int(c) for c,m in candidates.items() if m[rule]]
    return min(opts) if opts else None

def recommend(model_dir,device,rows,caps,ttft,e2e,binary,trace=None):
    root=Path(model_dir);model=json.loads((root/"model.json").read_text())
    why=domain(model,device,rows,caps)
    if why:return dict(status="refused",reason=why,choice=None)
    if min(ttft,e2e)<0 or len(set(caps))!=len(caps):raise ValueError("invalid grid or limits")
    clock=root/"step.bin"
    if digest(clock)!=model["binary"]:raise ValueError("profile digest mismatch")
    forecasts={};metrics={}
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp);inp=folder/"arrival.kvt"
        pack(inp,rows)
        for cap in caps:
            records,steps=simulate(binary,clock,inp,folder,cap)
            if len(records)!=len(rows):raise ValueError("incomplete simulation")
            if trace is not None:trace[cap]=steps
            forecasts[str(cap)]=records
            metrics[str(cap)]=score(records,ttft,e2e)
    selected=choose(metrics)
    return dict(status="forecast",choice=selected,p90_choice=choose(metrics,"p90"),device=device,
          unit="ns",binary=model["binary"],mode=model["mode"],engine=model["engine"],
          ttft_ns=ttft,e2e_ns=e2e,records=forecasts,candidates=metrics)

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="action",required=True)
    b=sub.add_parser("build")
    b.add_argument("prior",type=Path);b.add_argument("capture",type=Path);b.add_argument("dest",type=Path)
    b.add_argument("--device",required=True);b.add_argument("--mode",choices=MODES,default="residual")
    r=sub.add_parser("select")
    r.add_argument("profile",type=Path);r.add_argument("task",type=Path)
    r.add_argument("--binary",type=Path,default=Path(__file__).resolve().parents[1]/"bin/servefold-H")
    r.add_argument("--out",type=Path)
    a=p.parse_args(argv)
    if a.action=="build":
        model=build(a.prior,a.capture,a.dest,a.device,a.mode)
        result={k:model[k] for k in ("steps","mixed_steps","mode","binary","device")}
    else:
        data=json.loads(a.task.read_text())
        result=recommend(a.profile,data["device"],data["rows"],data["pages"],data["ttft_ns"],data["e2e_ns"],a.binary)
        if a.out:
            with a.out.open("x") as f:json.dump(result,f)
            result.pop("records",None)
    print(json.dumps(result,sort_keys=True))
    return 0
if __name__=="__main__":
    import sys
    raise SystemExit(cli(sys.argv[1:]))
