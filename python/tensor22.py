"""TP2 rank-bound clock provider and page selection using servefold-H."""
from pathlib import Path
import argparse,json,tempfile
from collections import defaultdict
from device22 import read_capture,digest,fit,export,midpoint
from free22 import samples,simulate,choose,score
import struct

ID="ServeFold.tp2/1"
def identity(meta):
    cfg=meta["cfg"]
    expected=dict(tensor_parallel_size=2,pipeline_parallel_size=1,dtype="bfloat16",max_num_seqs=12,
                  max_num_batched_tokens=384,block_size=16,async_scheduling=False,scheduler_reserve_full_isl=True,
                  enable_prefix_caching=True,enable_chunked_prefill=True,max_model_len=2048)
    if any(cfg[k]!=v for k,v in expected.items()):raise ValueError("unsupported TP2 profile")
    ranks=sorted(meta["ranks"],key=lambda r:r["rank"])
    aliases=[r["alias"] for r in ranks]
    if len(set(aliases))!=2 or [(r["rank"],r["size"],r["backend"]) for r in ranks]!=[(0,2,"nccl"),(1,2,"nccl")]:
        raise ValueError("two distinct local NCCL ranks required")
    return dict(aliases=aliases,**{k:meta[k] for k in ("torch","vllm","cfg")})

def verify(w,engine):
    ranks=sorted(w["ranks"],key=lambda r:r["rank"])
    if [r["alias"] for r in ranks]!=engine["aliases"]:raise ValueError("rank drift")
    for j,r in enumerate(ranks):
        if (r["rank"],r["size"],r["backend"])!=(j,2,"nccl"):raise ValueError("rank mismatch")
        if len(r["host_forward"])!=len(w["frames"]):raise ValueError("missing rank steps")

def build(src,dest,mode="service"):
    d=read_capture(src)
    engine=identity(d.pop("meta"));d.pop("done")
    seq=[]
    for key,w in d.items():
        if key.startswith("warm"):continue
        if not key.startswith(("batch","mixed","prefill")):raise ValueError("not a TP2 calibration set")
        verify(w,engine)
        seq.extend(samples(w))
    if mode not in ("service","nearest","plain"):raise ValueError("unknown calibration mode")
    base,delta=fit([(*r,0) for r in seq],"simple" if mode=="plain" else "mixed")
    if mode=="nearest":
        dec=defaultdict(list);pre=defaultdict(list)
        for t,b,_,_,ns in seq:(dec if t==b else pre)[t].append(ns)
        for i in range(1,385):
            buckets=dec if i<=12 else pre
            base[i]=midpoint(buckets[min(buckets,key=lambda v:(abs(v-i),v))])
        delta=[0]*65
    m=dict(schema=ID,engine=engine,unit="ns",mode=mode,calibration=digest(src),n=len(seq),
           fixed_ns=base,decode_ns=delta,scope="single-node TP2, measured aggregate, not per-link timings")
    dest=Path(dest);dest.mkdir()
    export(m,dest/"step.bin")
    m["profile"]=digest(dest/"step.bin")
    with (dest/"model.json").open("x") as f:json.dump(m,f,separators=(",",":"))
    return m

def pack(path,rows):
    keys=sorted(set(k for t,p,n,k in rows if k>=0))
    with path.open("xb") as f:
        f.write(struct.pack("<4siii",b"KVT1",1,len(keys)*8,len(keys)))
        f.write(struct.pack("<i",8)*len(keys)+struct.pack("<i",len(rows)))
        for t,p,n,k in rows:
            f.write(struct.pack("<qiiiii",t,p,n,-1,0,int(k>=0)))
            if k>=0:f.write(struct.pack("<i",keys.index(k)))

def predict(root,task,binary,trace=None):
    root=Path(root);model=json.loads((root/"model.json").read_text());clock=root/"step.bin"
    if model["schema"]!=ID or model["profile"]!=digest(clock):raise ValueError("wrong TP2 profile")
    if task["engine"]!=model["engine"]:return dict(status="refused",reason="unverified_engine_or_ranks")
    rows=task["rows"];caps=task["pages"]
    if not rows or not caps or min(caps)<144 or max(caps)>288:return dict(status="refused",reason="unsupported_grid")
    prev=0
    for t,p,n,k in rows:
        if t<prev or min(p,n)<1 or p+n>2048 or k< -1 or (k>=0 and p<=128):
            return dict(status="refused",reason="invalid_arrival_context_or_prefix")
        prev=t
    candidates={};records={}
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp);inp=folder/"tp.kvt";pack(inp,rows)
        for c in caps:
            v,s=simulate(binary,clock,inp,folder,c)
            if len(v)!=len(rows):raise ValueError("incomplete replica")
            if trace is not None:trace[c]=s
            candidates[str(c)]=score(v,task["ttft_ns"],task["e2e_ns"])
            records[str(c)]=v
    return dict(status="forecast",choice=choose(candidates),candidates=candidates,records=records,
                clock=model["profile"],mode=model["mode"],calibration=model["calibration"])

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="action",required=True)
    b=sub.add_parser("build");b.add_argument("src");b.add_argument("dest");b.add_argument("--mode",default="service")
    s=sub.add_parser("select");s.add_argument("root");s.add_argument("task",type=Path)
    s.add_argument("--binary",type=Path,default=Path(__file__).resolve().parents[1]/"bin/servefold-H")
    a=p.parse_args(argv)
    if a.action=="build":
        m=build(a.src,a.dest,a.mode);z={k:m[k] for k in ("profile","n","mode","engine")}
    else:z=predict(a.root,json.loads(a.task.read_text()),a.binary)
    print(json.dumps(z))
    return 0
if __name__=="__main__":raise SystemExit(cli(__import__("sys").argv[1:]))
