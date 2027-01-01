"""Pick every least-cost feasible J1 transfer threshold for each deadline and budget."""
import argparse,csv,json,subprocess,sys
from pathlib import Path
from tempfile import TemporaryDirectory
if __name__=='__main__':sys.path.insert(0,str(Path(__file__).resolve().parent))
import j1_23 as j
import transfer_grid23 as grid
from api18 import load_config
from workload import digest,inspect

BINARY=j.ROOT/'bin/select23'
MAX=2**63-1
METHODS=('cache','stop','cover','cut','local','splice')

def parse(cfg):
    points=cfg.pop('thresholds')
    if not isinstance(points,list) or not points or points!=sorted(set(j.number(q,1) for q in points)):
        raise ValueError('strictly increasing positive integer thresholds required')
    if (cfg.get('model','position')!='position' or set(cfg)&{'batch_alias','feedback_ns','advance23'}
        or 'min_pages' in cfg.get('transfer',{})):
        raise ValueError('select23 requires position clock, external arrivals and no preset min_pages or advance mode')
    tasks=cfg.pop('contracts')
    if not isinstance(tasks,list) or not tasks:raise ValueError('need one or more contracts')
    rules=[]
    for r in tasks:
        if set(r)!={'ttft_ns','e2e_ns','required_percent','budget_gpu_ns'}:raise ValueError('invalid contract fields')
        rules.append((j.number(r['ttft_ns'],0,MAX),j.number(r['e2e_ns'],0,MAX),
                      j.number(r['required_percent'],1,100),j.number(r['budget_gpu_ns'],0,MAX)))
    return points,rules

def answers(path):
    with path.open() as h:
        return [dict(contract=int(x['contract']),status=x['status'],needed=int(x['needed']),
                     ties=[int(q) for q in x['ties'].split('|')] if x['ties'] else [],
                     **{k:int(x[k]) if x[k] else None for k in ['selected','good','gpu_ns']})
                for x in csv.DictReader(h)]

def check_proof(root,points,rules,replicas,info):
    """Check coverage, accounting and dominance. Optional audit checks the simulation itself."""
    n=info['requests']
    with (root/'proof.csv').open() as f:rows=[{k:int(v) for k,v in r.items()} for r in csv.DictReader(f)]
    if len(rows)!=info['executions'] or sum(r['stopped'] for r in rows)!=info['stops']:
        raise ValueError('inconsistent proof count')
    best=[{} for _ in rules]
    need=[(n*r[2]+99)//100 for r in rules]
    with (root/'bounds.csv').open() as f:bounds=[{k:int(v) for k,v in r.items()} for r in csv.DictReader(f)]
    if [b['contract'] for b in bounds]!=list(range(len(rules))) or any(b['screened']!=info['screened'] for b in bounds):
        raise ValueError('missing or inconsistent necessary conditions')
    if info['screened']:
        if rows:raise ValueError('screening unexpectedly ran a simulation')
        for b,k,rule in zip(bounds,need,rules):
            if (b['capacity_id']<0 and b['cancel_id']<0 and b['max_good']>=k
                    and not b['overflow'] and replicas*b['drain_lower_ns']<=rule[3]):
                raise ValueError('unproved static rejection')
        return [winner(i,k,{}) for i,k in enumerate(need)]
    pos=0
    for r in rows:
        if pos>=len(points) or points[pos]!=r['source'] or not r['lo']<=r['source']<=r['last']<=r['hi']:
            raise ValueError('invalid or missing threshold interval')
        start=pos
        while pos<len(points) and points[pos]<=r['last']:pos+=1
        if points[pos-1]!=r['last']:raise ValueError('invalid interval endpoint')
        if r['stopped']!=(r['finished']<n) or r['finished']>n:raise ValueError('inconsistent drain')
        for i,rule in enumerate(rules):
            hits=n-r['miss_'+str(i)]
            price=replicas*r['at_ns']
            if r['failed'] or hits<need[i] or price>rule[3]:continue
            if r['stopped']:
                if not best[i] or price<=min(x[0] for x in best[i].values()):
                    raise ValueError('early stop could improve or tie')
            else:
                for q in points[start:pos]:best[i][q]=(price,hits)
    if pos!=len(points):raise ValueError('incomplete coverage')
    return [winner(i,k,d) for i,(k,d) in enumerate(zip(need,best))]

def winner(i,k,d):
    price=min((v[0] for v in d.values()),default=None)
    ties=[q for q,v in d.items() if v[0]==price]
    return dict(contract=i,needed=k,gpu_ns=price,selected=ties[0] if ties else None,
                good=d[ties[0]][1] if ties else None,ties=ties,
                status='infeasible' if not ties else 'tie' if len(ties)>1 else 'selected')

def audit(trace,root,payload,points,rules,n,replicas,choices):
    """Use a separate binary with no early exit or grid skipping and retain per-ID evidence."""
    ref=root/'audit'
    p=subprocess.run([grid.BINARY,trace,ref,'each','compact'],input=payload,text=True,capture_output=True)
    if p.returncode:raise ValueError(p.stderr.strip())
    if json.loads(p.stdout)['executions']!=len(points):raise ValueError('short grid audit')
    accept=[{} for _ in rules]
    receipts={}
    for q in points:
        d=ref/str(q)
        requests=d/'requests.csv'
        summary=d/'summary.json'
        meta=json.loads(summary.read_bytes())
        good=[0]*len(rules)
        done=count=end=0
        with requests.open() as f:
            for person in csv.DictReader(f):
                if int(person['id'])!=count:raise ValueError('unordered request identity')
                count+=1
                arrival,first,finish=(int(person[x]) for x in ['arrival_ns','first_ns','finish_ns'])
                end=max(end,finish)
                if person['status']!='ok':continue
                if not arrival<=first<=finish or int(person['ttft_ns'])!=first-arrival:
                    raise ValueError('invalid timestamps')
                done+=1
                for i,(a,b,_,_) in enumerate(rules):good[i]+=first-arrival<=a and finish-arrival<=b
        if count!=n or (count,done,end)!=(meta['requests'],meta['completed'],meta['drained_ns']):
            raise ValueError('incomplete reference')
        for i,(_,_,pct,cap) in enumerate(rules):
            if done==n and 100*good[i]>=pct*n and replicas*end<=cap:
                accept[i][q]=(replicas*end,good[i])
        receipts[q]=dict(requests=digest(requests),summary=digest(summary),completed=done,good=good)
    expected=[winner(i,(n*r[2]+99)//100,accept[i]) for i,r in enumerate(rules)]
    if choices!=expected:raise ValueError('independent replay disagrees')
    return dict(binary=digest(grid.BINARY),points=receipts,checked=n*len(points))

def run(config,out,*,method='cut',lanes=1,verify=False):
    config,out=Path(config).resolve(),Path(out).resolve()
    cfg=load_config(config)
    points,rules=parse(cfg)
    if method not in METHODS:raise ValueError('unknown selection method')
    j.number(lanes,1,2)
    src=(config.parent/cfg['trace']).resolve()
    out.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as temp:
        trace=src
        if src.suffix=='.csv':trace,ids,origin=j.normalize_csv(src,temp)
        elif src.suffix!='.kvt':raise ValueError('need CSV or external KVT1')
        meta=inspect(trace)
        if not meta['apc'] or meta['tree_rows'] or meta['requests']<1:raise ValueError('need external nonempty APC input')
        payload=j.parameters(cfg,meta['requests'])+' '.join(map(str,[len(points),*points]))+'\n'
        query=str(len(rules))+'\n'+''.join(' '.join(map(str,r))+'\n' for r in rules)
        stamp=dict(config=digest(config),input=digest(src),trace=digest(trace),binary=digest(BINARY),
                   sdk=digest(Path(__file__)),parameters=digest(Path(j.__file__)))
        r=subprocess.run([BINARY,trace,out,method,str(lanes)],input=payload+query,text=True,capture_output=True)
        if r.returncode:raise ValueError(r.stderr.strip())
        result=json.loads(r.stdout)
        n=result['requests']
        replicas=cfg['pool']['instances']
        choices=answers(out/'choice.csv')
        if n!=meta['requests'] or choices!=check_proof(out,points,rules,replicas,result):
            raise ValueError('choice and proof disagree')
        stamp.update(choices=digest(out/'choice.csv'),proof=digest(out/'proof.csv'),bounds=digest(out/'bounds.csv'))
        if src.suffix=='.csv':
            stamp.update(ids=digest(ids),origin_ns=origin)
            ids.rename(out/'ids.csv')
        if verify:result['audit']=audit(trace,out,payload,points,rules,n,replicas,choices)
        result.update(inputs=stamp,method=method,thresholds=points,contracts=rules,choices=choices)
    with (out/'result.json').open('x') as f:json.dump(result,f,indent=1)
    return result

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('config')
    p.add_argument('out')
    p.add_argument('--method',choices=METHODS,default='cut')
    p.add_argument('--lanes',type=int,choices=(1,2),default=1)
    p.add_argument('--verify',action='store_true')
    r=run(**vars(p.parse_args(argv)))
    print(json.dumps(dict(choices=r['choices'],executions=r['executions'],verified_rows=r.get('audit',{}).get('checked'))))
    return 0

if __name__=='__main__':sys.exit(cli(sys.argv[1:]))
