"""Cold-window decision and one-action rerouting on the installed ServeFold SDK."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import servefold as sf

HERE = Path(__file__).resolve().parent
SDK = Path(sf.__file__).resolve().parents[1]
POLICIES = [dict(name='least',route='least'),dict(name='kv',route='kv'),
            dict(name='capped',policy=str(SDK/'examples/online20/capped.py'),parameters={'slack':1}),
            dict(name='credit',policy=str(HERE/'credit.py'))]
SLO = dict(ttft_ms=250,e2e_ms=5000,min_rate=0.95)

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def load(p):
    return json.loads(p.read_bytes())

def save(p,value):
    p.write_text(json.dumps(value,indent=2,ensure_ascii=False)+'\n',encoding='utf8')

def rows(p):
    with p.open(newline='') as f:
        return list(csv.DictReader(f))

def write_rows(p,table):
    with p.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=table[0].keys())
        w.writeheader()
        w.writerows(table)

def run_study(trace,folder,m,graph=None,control=False,policies=POLICIES):
    common=dict(pool=dict(instances=m,pages=32768,batch=24,budget=768),
                model='position',admission='grant',apc='on',slo=SLO)
    if graph:
        common.update(interaction=str(graph.resolve()))
    else:
        common.update(period_ns=10_000_000,delay_ns=2_000_000)
    cfg=dict(trace=str(trace.resolve()),cases=policies,common=common,seed=22,events=control)
    if control:
        cfg['intervention']=dict(case='kv',first_visible=True)
    result=sf.study(cfg,folder,resume=folder.exists())
    if result['status']!='complete':
        raise ValueError('candidate list incomplete')
    return result

def audit_control(folder,mapping):
    status=load(folder/'study.json')['intervention']
    if status['status']!='complete':
        return status
    ref=folder/'cells/kv'
    other=folder/'control/alternate'
    same=folder/'control/same'
    if any(digest(ref/f)!=digest(same/f) for f in ('requests.csv','events.csv')):
        raise ValueError('forcing original machine changed resource events or output')
    comp=load(folder/'control/alternate-diff/comparison.json')
    cut=comp['intervention']
    data=rows(folder/'control/alternate-diff/impact.csv')
    changes=[]
    ids={int(r['id']):r['external_id'] for r in rows(mapping)}
    for a,b in zip(rows(ref/'decisions.csv'),rows(other/'decisions.csv'),strict=True):
        if a['proposed_instance']!=b['proposed_instance']:
            changes.append([int(a['dispatch_id']),int(a['id']),int(b['id']),int(a['proposed_instance']),int(b['proposed_instance'])])
    if not cut['verified'] or len(data)!=len(ids) or {int(r['id']) for r in data}!=ids.keys():
        raise ValueError('missing or mismatched identity')
    recovered=[ids[int(r['id'])] for r in data if r['crossing']=='recovered']
    lost=[ids[int(r['id'])] for r in data if r['crossing']=='new_miss']
    return dict(cut=cut,external_id=ids[cut['id']],first_proposal_change=changes[:1],
                proposal_changes_by_order=len(changes),resource_event=comp['event_comparison'],
                effects=comp['effect'],recovered=recovered,new_miss=lost,net=len(recovered)-len(lost),
                delta_e2e_sum_ns=sum(int(r['delta_e2e_ns']) for r in data))

def evaluate(d,m,name):
    path=d/f'm{m}'/'cells'/name
    r=load(path/'metrics.json')
    requests=rows(path/'requests.csv')
    n=len(requests)
    if n!=4096 or {int(x['id']) for x in requests}!=set(range(n)):
        raise ValueError('incomplete window')
    latency=[(int(x['first'])-int(x['send']),int(x['finish'])-int(x['send'])) for x in requests]
    p90=sorted(y for x,y in latency)[(9*n-1)//10]
    def good(mult):
        return sum(mult*x<=250_000_000 and mult*y<=5_000_000_000 for x,y in latency)
    joint=good(1)
    if joint!=r['slo_good'] or p90!=r['p90_e2e_ns'] or r['feasible']!=(20*joint>=19*n):
        raise ValueError('independent SLO mismatch')
    return dict(m=m,name=name,good=joint,strict=good(2),p90=p90,hit=r['hit_tokens'],
                preempt=r['preempt'],gpu_ns=r['gpu_ns'],finish_ns=r['finish_ns'])

def best(grid,score='good'):
    feasible=[x for x in grid if x[score]>=3892]
    return min(feasible,key=lambda x:(x['m'],x['p90']),default=None)

def lock(grid):
    pick=best(grid)
    def key(r):
        return [r['m'],r['name']] if r else None
    return dict(capped=key(best([x for x in grid if x['name']=='capped'])),
                search=key(pick),reserve=[min(4,pick['m']+1),pick['name']] if pick else None)

def decisions(grid,picks):
    oracle=best(grid)
    outcome={}
    for name,k in picks.items():
        if k is None:
            outcome[name]={'status':'abstain'}
            continue
        chosen=next(x for x in grid if [x['m'],x['name']]==k)
        outcome[name]=dict(good=chosen['good'],pass_slo=chosen['good']>=3892,
            extra_workers=chosen['m']-oracle['m'] if oracle and chosen['good']>=3892 else None,
            avoidable_miss=bool(oracle and chosen['good']<3892))
    return dict(oracle=oracle,strict_oracle=best(grid,'strict'),outcome=outcome)

def qwen(source,out):
    out.mkdir(parents=True,exist_ok=True)
    results={}
    for start in (0,20736,120000):
        d=out/str(start)
        inputs=d/'input'
        if not inputs.exists():
            sf.ingest(source,inputs,format='qwen-b',start=start,limit=4096)
        manifest=load(inputs/'manifest.json')
        if (manifest['start']!=start or manifest['source_sha256']!=digest(source)
                or manifest['trace_sha256']!=digest(inputs/'trace.csv')
                or manifest['ids_sha256']!=digest(inputs/'ids.csv')):
            raise ValueError('changed source or window')
        grid=[]
        for m in (2,3,4):
            run_study(inputs/'trace.csv',d/f'm{m}',m,control=m==4)
            grid.extend(evaluate(d,m,p['name']) for p in POLICIES)
        write_rows(d/'grid.csv',grid)
        if not start:
            picks=lock(grid)
            freeze=dict(picks=picks,grid=digest(d/'grid.csv'),source=manifest['source_sha256'],
                        code=digest(Path(__file__)),policy=digest(HERE/'credit.py'))
            path=out/'lock.json'
            if path.exists() and load(path)!=freeze:
                raise ValueError('development lock changed')
            save(path,freeze)
        results[start]=dict(**decisions(grid,picks),control=audit_control(d/'m4',inputs/'ids.csv'))
        save(out/'decision.json',results)
        print(start,picks,results[start]['outcome'],results[start]['control'].get('net'),flush=True)
    return results

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('source',type=Path)
    parser.add_argument('out',type=Path)
    args=parser.parse_args()
    qwen(args.source.resolve(),args.out.resolve())
