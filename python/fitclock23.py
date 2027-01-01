"""Calibrate the two synchronous TP1 profiles from unmodified, busy batch records."""
import argparse,csv,hashlib,json
from collections import Counter,defaultdict
from pathlib import Path
from statistics import median
from bisect import bisect_left

MAGIC="SF23_NS_TP1_B12_Q384_V1"
PHASES=("dec","pure","mixed")

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def interpolate(points,n):
    keys=sorted(points)
    i=bisect_left(keys,n)
    if i==0 or i==len(keys):return points[keys[0 if not i else -1]]
    a,b=keys[i-1:i+1]
    return round((points[a]*(b-n)+points[b]*(n-a))/(b-a))

def differences(expected,actual):
    errors={}
    for key,value in expected.items():
        got=actual.get(key)
        if key=="pages":
            matches=isinstance(got,list) and bool(got) and all(x in value for x in got)
        else:
            matches=type(got) is type(value) and got==value
        if not matches:errors[key]=dict(expected=value,observed=got)
    return errors

def coverage(points,n,observed):
    if observed:return "shape_seen"
    if n in points:return "width_only"
    return "interpolated" if points[0]<n<points[-1] else "clipped"

def _parent(root):
    original=root/"tp1.txt"
    meta=json.loads((root/"tp1-domain.json").read_bytes())
    lines=original.read_text().splitlines()
    if sha(original)!=meta["profile"] or lines[0]!=MAGIC or len(lines)!=7:
        raise ValueError("base profile and domain mismatch")
    support=json.loads((root/"tp1-support.json").read_bytes())
    if support["source"]!=meta["source"] or support["parent"]!=meta["profile"]:
        raise ValueError("shape support does not match the parent clock")
    return meta,lines,support

def _read(root,frames,environment):
    if frames.is_dir():raise ValueError("simulated batches are for --inspect only")
    meta,lines,support=_parent(root)
    seen={(k,t,d,b):n for k,t,d,b,n in support["counts"]}
    expected=dict(**support["environment"],frames=sha(frames))
    errors={};status="unverified";declared_pages=None
    if environment is not None:
        actual=json.loads(Path(environment).read_bytes())
        errors=differences(expected,actual)
        declared_pages=actual.get("pages")
        status="mismatch" if errors else "declared_match"
    count=Counter();examples={};cost=Counter()
    records=[defaultdict(list),defaultdict(list)]
    with frames.open(newline="",encoding="utf8") as f:
        reader=csv.DictReader(f)
        for r in reader:
            k,t,d,b,c,g=(int(r[h]) for h in ("k","tokens","decode","batch","compute","busy_gap"))
            if k not in (0,1) or not (0<=d<=b<=12 and 1<=b<=t<=384 and (d==b)==(d==t)) or c<=0 or g<0:
                raise ValueError("expected two TP1 workers, B12 Q384, positive duration and nonnegative busy gap")
            phase="dec" if t==d else "mixed" if d else "pure"
            records[k][phase].append((t,c+g))
            band=coverage(meta["domain"][k][phase]["support"],t,(k,t,d,b) in seen)
            count[band]+=1;cost[band]+=c+g
            if band!="shape_seen" and band not in examples:
                examples[band]=dict(line=reader.line_num,k=k,tokens=t,decode=d,batch=b,phase=phase)
    if not count:raise ValueError("no step observations")
    report=dict(environment=status,declared_pages=declared_pages,differences=errors,parent_rows=dict(count),busy_ns=dict(cost),
                examples=examples,frames=expected["frames"],parent=meta["profile"])
    return meta,lines,records,report

def inspect_cell(root,cell):
    """Audit an existing tp1-4090 cell. Never turn simulated durations into training data."""
    meta,lines,support=_parent(root)
    clock=json.loads((cell/"clock.json").read_bytes())
    if clock["profile"]!=meta["profile"]:raise ValueError("cell is not priced by this parent clock")
    seen={tuple(x[:-1]):x[-1] for x in support["context_counts"]}
    reduced=Counter()
    for key,n in seen.items():reduced[key[:4]]+=n
    if reduced!={tuple(x[:4]):x[-1] for x in support["counts"]}:
        raise ValueError("context support differs from shape support")
    prices=[list(map(int,s.split())) for s in lines[1:]]
    count=Counter();charge=Counter();examples={}
    buckets=[{h:dict(observed=0,interpolated=0,endpoint=0) for h in PHASES} for _ in range(2)]
    with (cell/"batches.csv").open(encoding="utf8",newline="") as stream:
        reader=csv.DictReader(stream)
        for r in reader:
            k,t,d,b,c,p,start,end=(int(r[h]) for h in ("instance","tokens","decode","batch",
                                                        "context","pairs","start_ns","end_ns"))
            phase="dec" if t==d else "mixed" if d else "pure"
            if (k not in (0,1) or not 1<=t<=len(prices[k*3+PHASES.index(phase)])
                    or end-start!=prices[k*3+PHASES.index(phase)][t-1]):
                raise ValueError(f"step price differs at line {reader.line_num}")
            key=(k,t,d,b,c,p)
            band=coverage(meta["domain"][k][phase]["support"],t,key[:4] in reduced)
            orig={"interpolated":"interpolated","clipped":"endpoint"}.get(band,"observed")
            buckets[k][phase][orig]+=1
            if band=="shape_seen":band="all_coordinates" if key in seen else "shape_only"
            count[band]+=1;charge[band]+=end-start
            if band not in examples:
                examples[band]=dict(line=reader.line_num,instance=k,tokens=t,decode=d,batch=b,
                     context=c,pairs=p,start_ns=start,end_ns=end,training_count=seen.get(key,0))
    if buckets!=clock["price_buckets"]:raise ValueError("cell price buckets differ from batches")
    return dict(source="simulation",parent=meta["profile"],steps=sum(count.values()),
                parent_rows=dict(count),charged_ns=dict(charge),examples=examples)

def inspect(root,frames,environment=None):
    root,frames=Path(root),Path(frames)
    if frames.is_dir():
        if environment is not None:raise ValueError("do not attach a measured environment to a simulation")
        return inspect_cell(root,frames)
    return _read(root,frames,environment)[-1]

def fit(root,frames,dest,environment=None):
    root,frames,dest=map(Path,(root,frames,dest))
    original=root/"tp1.txt"
    meta,lines,records,report=_read(root,frames,environment)
    if report["differences"]:
        raise ValueError("training environment mismatch: "+", ".join(report["differences"]))
    output=[MAGIC];info=[]
    for k,worker in enumerate(records):
        desc={}
        for j,phase in enumerate(PHASES):
            base=list(map(int,lines[1+3*k+j].split()))
            obs=worker[phase]
            if not obs:raise ValueError(f"no {phase} rows for worker {k}")
            if phase=="pure":
                groups=defaultdict(list)
                for n,val in obs:groups[n].append(val)
                allowed={n:round(median(v)) for n,v in groups.items() if len(v)>=5}
                if not allowed:raise ValueError(f"no pure width with at least five rows on worker {k}")
                prices=[interpolate(allowed,i) for i in range(1,385)]
                meta["domain"][k][phase]=dict(n=sum(len(groups[n]) for n in allowed),support=sorted(allowed))
                desc[phase]=dict(rows=len(obs),anchors=allowed,
                                 below_five={t:len(xs) for t,xs in groups.items() if t not in allowed})
            else:
                ratio=median(v/base[n-1] for n,v in obs)
                prices=[round(v*ratio) for v in base]
                desc[phase]=dict(rows=len(obs),scale=ratio)
            if min(prices)<=0:raise ValueError("nonpositive price after scaling")
            output.append(" ".join(map(str,prices)))
        info.append(desc)
    dest.mkdir()
    newline=b"\r\n" if b"\r\n" in original.read_bytes() else b"\n"
    out=dest/"tp1.txt"
    out.write_bytes(newline.join(x.encode() for x in output)+newline)
    result=meta|dict(parent=meta["profile"],profile=sha(out),development_csv=report["frames"],calibration=info,
                     input_review=report)
    (dest/"tp1-domain.json").write_text(json.dumps(result,indent=2),encoding="utf8")
    return result

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("root",type=Path);p.add_argument("frames",type=Path);p.add_argument("dest",type=Path,nargs="?")
    p.add_argument("--environment",type=Path,help="declared machine, engine, and CSV fingerprint")
    p.add_argument("--inspect",action="store_true",help="report parent coverage without writing prices")
    a=p.parse_args(argv)
    if a.inspect:
        if a.dest:p.error("omit dest for --inspect")
        result=inspect(a.root,a.frames,a.environment)
    else:
        if not a.dest:p.error("fitting needs a destination")
        result=fit(a.root,a.frames,a.dest,a.environment)
    print(json.dumps(result))
    return 0

if __name__=="__main__":raise SystemExit(cli(__import__("sys").argv[1:]))
