"""Fit, freeze and compare synchronous TP1 batches. Standard library, integer ns."""
import argparse, bisect, collections, csv, datetime, hashlib, json, math, statistics, struct, subprocess, tarfile
from pathlib import Path
from cases20 import hold, capacity_grid

def digest(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def store(p,d):
    with Path(p).open('x') as f:json.dump(d,f,indent=2)
def unpack(p):
    items={}
    with tarfile.open(p) as f:
        for m in f:
            if m.isfile() and m.name.endswith('.json'):
                k=Path(m.name).stem
                if k in items:raise ValueError('duplicate case')
                items[k]=json.load(f.extractfile(m))
    return items
def stamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()
def p90(a):
    return sorted(a)[math.ceil(.9*len(a))-1]
def shape(frame):
    batch=frame['batch']
    return sum(r[1] for r in batch),sum(k==1 and o>0 for i,k,c,o in batch)
def interp(points,x):
    ks=sorted(points)
    j=bisect.bisect_left(ks,x)
    if j==0:return points[ks[0]]
    if j==len(ks):return points[ks[-1]]
    l,r=ks[j-1:j+1]
    return round(((r-x)*points[l]+(x-l)*points[r])/(r-l))
def table(p,fixed,dec):
    with Path(p).open('xb') as f:
        f.write(struct.pack('<4q',0,0,0,0))
        f.write(struct.pack('<4097q',*fixed))
        for b in range(1,65):f.write(struct.pack('<q',dec[b])*4096)
def fit(src,out):
    items=unpack(src)
    pre=collections.defaultdict(list)
    dec=collections.defaultdict(list)
    for name,d in items.items():
        if not name.startswith(('prefill','batch','mixed')):continue
        for row in d['frames']:
            n,b=shape(row)
            if not b:pre[n].append(row['end']-row['start'])
            if b==n:dec[b].append(row['end']-row['start'])
    def med(x):return {k:round(statistics.median(v)) for k,v in x.items()}
    a,c=med(pre),med(dec)
    if min(c)!=1 or max(c)!=12 or max(a)!=384:raise ValueError('incomplete batch calibration')
    # Subtract the pure decode baseline from its token bucket. The table accepts
    # only nonnegative incremental decoder costs. No past-KV coefficient inferred.
    fixed=[interp(a,n) for n in range(4097)]
    for n in range(1,13):fixed[n]=min(fixed[n],interp(c,n))
    delta=[0]+[max(0,interp(c,b)-fixed[min(b,12)]) for b in range(1,65)]
    table(out/'step.bin',fixed,delta)
    table(out/'unit.bin',[1]*4097,[0]*65)
    store(out/'fit.json',dict(train=digest(src),model=items['meta']['cfg'],prefill=a,decode=c,
          layout=items['meta'].get('kv_layout'),
          n_prefill={k:len(v) for k,v in pre.items()},n_decode={k:len(v) for k,v in dec.items()},
          clock=digest(out/'step.bin'),fitted=stamp(),scope='whole step, prefill tokens and decode count only'))
def pack(path,rows):
    keys=sorted(set(r[3] for r in rows if r[3]>=0))
    with path.open('xb') as f:
        f.write(struct.pack('<4siii',b'KVT1',1,8*len(keys),len(keys)))
        f.write(struct.pack('<i',8)*len(keys))
        f.write(struct.pack('<i',len(rows)))
        for t,p,n,key in rows:
            f.write(struct.pack('<qiiiii',t,p,n,-1,0,int(key>=0)))
            if key>=0:f.write(struct.pack('<i',keys.index(key)))
def dispatch(exe,stem,rows,cap,clock):
    f=stem.with_suffix('.kvt')
    pack(f,rows)
    cmd=[exe,f,stem,cap,1,1,12,384,1,1,1,2**63-1,2**63-1,clock]
    with stem.with_suffix('.trace').open('xb') as log:
        subprocess.run(list(map(str,cmd)),stdout=log,check=True)
    with Path(f'{stem}.{cap}.1.csv').open() as f:
        next(f)
        records={int(a[0]):list(map(int,a[1:])) for a in csv.reader(f)}
    assert set(records)==set(range(len(rows)))
    return records
def metrics(r,rows):
    a=[r[i] for i in range(len(rows))]
    tt=[u-t for t,_,u,*_ in a]
    ee=[z-t for t,_,_,z,*_ in a]
    tp=[(z-u)/(rows[i][2]-1) for i,(t,_,u,z,*_) in enumerate(a) if rows[i][2]>1]
    end=max(x[3] for x in a)
    return dict(done=len(a),finish_ns=end,ttft90=p90(tt),e2e90=p90(ee),tpot90=p90(tp) if tp else None,
                hit=sum(x[4] for x in a),preempt=sum(x[5] for x in a),computed=sum(x[6] for x in a),
                req_s=len(a)*1e9/end,tok_s=sum(x[2] for x in rows)*1e9/end,
                failed=sum(x>900000000 or y>1400000000 for x,y in zip(tt,ee)))
def seal(exe,src,out,budget=False):
    out.mkdir()
    fit(src,out)
    plan={}
    capacities=capacity_grid(json.loads((out/'fit.json').read_text())['layout']) if budget else (144,145,288)
    for offset in ((7,) if budget else (7,19)):
        for name,cap,rows in hold(offset,capacities):
            rec=dispatch(exe,out/name,rows,cap,out/'step.bin')
            plan[name]=dict(rows=rows,cap=cap,metrics=metrics(rec,rows),records=rec)
    store(out/'forecast.json',plan)
    files={p.name:digest(p) for p in sorted(out.iterdir())}
    store(out/'seal.json',dict(files=files,utc=stamp(),binary=digest(exe),script=digest(__file__),
          input_generator=digest(Path(__file__).with_name('cases20.py'))))
    print(stamp(),digest(out/'seal.json'),len(plan))
    for name,case in plan.items():print(name,case['metrics'])
def parse_trace(path):
    result=[]
    for line in path.read_text().splitlines():
        x=line.split()
        assert x[0]=='S' and x[-3]=='F'
        victims=[];grants=[]
        for s in x[4:-3]:
            if s.startswith('-'):victims.append(-int(s))
            else:
                i,k,c,h=map(int,s.split(','))
                grants.append([i,k,c-k])
        result.append([int(x[3]),int(x[-2]),sorted(victims),grants])
    return result
def diff(x,y):
    for i,(a,b) in enumerate(zip(x,y)):
        if a!=b:return dict(at=i,real=a,sim=b)
    if len(x)!=len(y):
        j=min(len(x),len(y))
        return dict(at=j,real=x[j:j+1],sim=y[j:j+1])
def real_records(w):
    base=w['base']
    used=collections.Counter();pre=collections.Counter();hits=collections.Counter()
    first={};live=set()
    for f in w['frames']:
        for i in f['preempt']:
            pre[i]+=1
            live.discard(i)
        for i,k,c,o in f['batch']:
            if i not in live:hits[i]+=c
            live.add(i)
            used[i]+=k
            first.setdefault(i,f['start']-base)
    return {int(i):[w['rows'][int(i)][0],first[int(i)],v['response'][0]-base,v['response'][-1]-base,
                    hits[int(i)],pre[int(i)],used[int(i)]] for i,v in w['records'].items()}
def control(exe,folder,w,unit):
    actual=real_records(w)
    frames=w['frames']
    rows=[[w['records'][str(i)]['round'],p,n,g] for i,(_,p,n,g) in enumerate(w['rows'])]
    stem=folder/w['name']
    simulated=dispatch(exe,stem,rows,w['pages'],unit)
    real=[[f['launch_free'],f['final_free'],f['preempt'],[r[:3] for r in f['batch']]] for f in frames]
    trace=parse_trace(stem.with_suffix('.trace'))
    matches=0
    for i,(sent,a,x,y,h,b,c) in simulated.items():
        if max(a+1,x,y)<=len(frames) and a>=0 and min(x,y)>=1:
            lag=w['base']
            matches+=actual[i][1:]==[frames[a]['start']-lag,frames[x-1]['end']-lag,frames[y-1]['end']-lag,h,b,c]
    return dict(first_diff=diff(real,trace),matching_records=matches,steps=len(frames),sim_steps=len(trace),
                real_digest=hashlib.sha256(json.dumps(real).encode()).hexdigest(),sim_digest=hashlib.sha256(json.dumps(trace).encode()).hexdigest())

def compare(exe,src,seal_dir,out):
    out.mkdir()
    signed=json.loads((seal_dir/'seal.json').read_text())
    for file,sha in signed['files'].items():assert digest(seal_dir/file)==sha
    assert digest(exe)==signed['binary']
    cases=unpack(src)
    fits=json.loads((seal_dir/'fit.json').read_text())
    training=dict(fits['model'])
    sample=dict(cases['meta']['cfg'])
    if fits.get('layout') is not None:
        if fits['layout']!=cases['meta']['kv_layout']:
            raise ValueError('model or KV cache geometry differs from the calibration')
        del training['model'],sample['model']
    if training!=sample:
        raise ValueError('holdout engine configuration differs from the calibration')
    forecast=json.loads((seal_dir/'forecast.json').read_text())
    results=[]
    for name,w in cases.items():
        if name in ['meta','done'] or name.startswith('warm'):continue
        pred=forecast[name]
        assert w['rows']==pred['rows'] and pred['cap']==w['pages']
        obs=real_records(w)
        rec=metrics(obs,w['rows'])
        diag=control(exe,out,w,seal_dir/'unit.bin')
        expected=pred['metrics']
        err={k:round((expected[k]/rec[k]-1)*100,4) for k in ['ttft90','e2e90','tpot90','tok_s']}
        coverage=collections.Counter()
        for f in w['frames']:
            n,b=shape(f)
            coverage['decode_exact' if n==b and str(b) in fits['decode'] else
                     'prefill_exact' if not b and str(n) in fits['prefill'] else
                     'mixed' if n>b>0 else 'interpolation_or_clamp']+=1
        actual=[[f['launch_free'],f['final_free'],f['preempt'],[r[:3] for r in f['batch']]] for f in w['frames']]
        trace=parse_trace(seal_dir/(name+'.trace'))
        per_id=[]
        for i,x in obs.items():
            p=pred['records'][str(i)]
            per_id.append(dict(id=i,actual=x,predicted=p,ttft_delta_ns=p[2]-x[2],e2e_delta_ns=p[3]-x[3]))
        results.append(dict(case=name,measured=rec,forecast=expected,error_pct=err,control=diag,
                            first_planned_diff=diff(actual,trace),coverage=coverage,per_id=per_id))
        print(name,diag['steps'],diag['matching_records'],diag['first_diff'] and diag['first_diff']['at'],err,rec['preempt'])
    decisions=[]
    for window in sorted(set(z['case'].rsplit('-',1)[0] for z in results)):
        group=[r for r in results if r['case'].rsplit('-',1)[0]==window]
        expected_cases={name for name in forecast if name.rsplit('-',1)[0]==window}
        if {r['case'] for r in group}!=expected_cases:
            raise ValueError('holdout capacity set differs from the signed window')
        for a,b in [(900,1400),(200,400),(500,900),(1200,1800),(1800,2500)]:
            def feasible(what):
                return sorted(int(r['case'].split('-')[-1]) for r in group if
                              r[what]['ttft90']<=a*10**6 and r[what]['e2e90']<=b*10**6)
            actual,model=feasible('measured'),feasible('forecast')
            decisions.append(dict(window=window,limits_ms=[a,b],actual=actual,predicted=model,
                                  false_accept=sorted(set(model)-set(actual)),false_reject=sorted(set(actual)-set(model)),
                                  extra_pages=model[0]-actual[0] if model and actual else None))
    store(out/'comparison.json',dict(archive=digest(src),seal=digest(seal_dir/'seal.json'),
                                    measured_utc=stamp(),results=results,decisions=decisions))
    print('slo',len(decisions),'false accepts',sum(len(x['false_accept']) for x in decisions),
           'false rejects',sum(len(x['false_reject']) for x in decisions))
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('mode',choices=['seal','budget','compare'])
    for arg in ['exe','src','seal_dir']:p.add_argument(arg,type=Path)
    p.add_argument('out',type=Path,nargs='?')
    args=p.parse_args()
    if args.mode!='compare':seal(args.exe,args.src,args.seal_dir,args.mode=='budget')
    else:compare(args.exe,args.src,args.seal_dir,args.out)
