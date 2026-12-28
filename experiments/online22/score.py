"""Retrospective analysis only. Do not import in a serving process."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import sys

def read(path):
    with path.open(newline='') as f:
        return list(csv.DictReader(f))

def data(path):
    return json.loads(path.read_bytes())

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def world(root,n,verify=False):
    req=sorted(read(root/'requests.csv'),key=lambda r:int(r['id']))
    if [int(r['id']) for r in req]!=list(range(n)):
        raise ValueError('identity')
    e2e=[int(r['finish'])-int(r['send']) for r in req]
    first=[int(r['first'])-int(r['send']) for r in req]
    good={i for i,(t,e) in enumerate(zip(first,e2e)) if t<=250_000_000 and e<=5_000_000_000}
    score=dict(good=len(good),p90_ns=sorted(e2e)[(9*n-1)//10],sum_ns=sum(e2e),
               computed=sum(int(r['computed']) for r in req),hit=sum(int(r['hit']) for r in req),
               gpu_ns=data(root/'metrics.json')['gpu_ns'])
    assert score['good']==data(root/'metrics.json')['slo_good']
    if not verify:
        return score
    decisions=read(root/'decisions.csv')
    views=[json.loads(s) for s in (root/'views.jsonl').read_text().splitlines()]
    off=[]
    for i,(x,r,v) in enumerate(zip(decisions,req,views,strict=True)):
        assert v[:5]==[i,0,i,int(r['send']),int(r['send'])]
        assert int(x['dispatch_id'])==i==int(x['id']) and not int(x['attempt'])
        assert x['actual_instance']==r['instance']
        proposal=min(range(len(v[6])),key=lambda j:(-v[6][j][1],v[6][j][0],j))
        if int(x['actual_instance'])!=proposal:
            off.append(i)
    return dict(score=score,good=good,delay=e2e,off=off,view=views,req=req)

def utility(s):
    return -s['good'],s['p90_ns'],s['sum_ns']

def audit(root,n):
    names={int(r['id']):r['external_id'] for r in read(root/'raw/ids.csv')}
    x=world(root/'deployed',n,True)
    if not (root/'proposal/choice.json').exists():
        assert not x['off']
        return dict(status='no_cut',base=x['score'],details=data(root/'no_cut.json'))
    cut=data(root/'proposal/choice.json')
    k=cut['id']
    base=cut['offer']['base']
    other=cut['offer']['alternate']
    y=world(root/'other',n,True)
    a,b=(x,y) if cut['chosen']==base else (y,x)
    assert a['off']==[] and b['off']==[k]
    assert a['view'][:k+1]==b['view'][:k+1]
    v=a['view'][k]
    assert (v[5],v[3],v[6])==(cut['prompt'],cut['send_ns'],[list(z) for z in zip(cut['unfinished'],cut['pages'])])
    assert int(a['req'][k]['instance'])==base and int(b['req'][k]['instance'])==other
    scores={base:a['score'],other:b['score']}
    best=min(scores,key=lambda j:utility(scores[j]))
    selections={rule:cut['offer'][rule] for rule in ('base','least','capped','credit','cheap')}
    selections.update(simulator=cut['chosen'],median_only=cut['median_only'])
    outcomes={}
    for rule,j in selections.items():
        outcomes[rule]=dict(action=j,regret_good=scores[best]['good']-scores[j]['good'],
                            best=utility(scores[j])==utility(scores[best]),
                            delta_cut_ns=b['delay'][k]-a['delay'][k] if j==other else 0)
    effects=[b['delay'][i]-a['delay'][i] for i in range(n)]
    prior=[i for i in range(k) if int(a['req'][i]['finish'])>v[3]]
    proxy=set()
    for j,q in enumerate(cut['unfinished']):
        if q:
            proxy.update([i for i in range(k) if int(a['req'][i]['instance'])==j][-q:])
    hit=[int(t['req'][k]['hit']) for t in (a,b)]
    next_pick=next((i for i in range(k+1,n) if a['req'][i]['instance']!=b['req'][i]['instance']),None)
    return dict(status=cut['status'],id=k,key=names[k],base=a['score'],alternate=b['score'],selections=outcomes,
                trigger=cut['offer'],choice_sha256=sha(root/'proposal/choice.json'),oracle=best,
                simulator_differs_from_cheap=cut['chosen']!=cut['offer']['cheap'],
                simulator_differs_from_median=cut['chosen']!=cut['median_only'],
                hit=hit,real_extra_positions=hit[0]-hit[1],snapshot_exact=hit==[16*cut['pages'][j] for j in (base,other)],
                target_delta_ns=effects[k],worst_loss_ns=max(effects),worst_loss_key=names[effects.index(max(effects))],
                inflight=len(prior),wrong_assumed=sorted(proxy-set(prior)),missed_active=sorted(set(prior)-proxy),
                affected_prior=[names[i] for i in prior if effects[i]],
                changes=sum(1 for t in effects if t),next_changed_route=next_pick,
                recovered=[names[i] for i in sorted(b['good']-a['good'])],
                new_miss=[names[i] for i in sorted(a['good']-b['good'])])

def score_capacity(choice,best,capacity,n):
    if choice==best:
        status='right' if choice else 'both_refuse'
    elif choice is None:
        status='miss'
    elif 20*capacity[str(choice)]<19*n:
        status='unsafe'
    else:
        status='excess'
    return dict(choice=choice,best=best,status=status,extra=choice-best if status=='excess' else 0)

def main(out):
    result={}
    plan=data(out/'lock.json')
    totals={}
    for grid in sorted(out.glob('*/grid.json')):
        r=data(grid)
        d=grid.parent
        assert r['trace']==sha(d/'trace.csv') and r['lock']==sha(out/'lock.json')
        n=r['n']
        audit_row=audit(d,n)
        global_arms={name:world(d/name,n) for name in ('least','credit','capped2','capped3','capped4')}
        for m,count in r['capacity'].items():
            assert global_arms['capped'+m]['good']==count
        methods=plan['forecasts'][str(r['speed'])]['choice']
        capacity={k:score_capacity(m,r['best'],r['capacity'],n) for k,m in methods.items()}
        for k,rec in capacity.items():
            totals.setdefault(k,Counter())[rec['status']]+=1
        result[d.name]=dict(speed=r['speed'],intervention=audit_row,capacity=capacity,policies=global_arms)
        print(d.name,audit_row.get('id'),audit_row['base']['good'],audit_row.get('alternate',{}).get('good'),
              audit_row.get('target_delta_ns'),{k:v['action'] for k,v in audit_row.get('selections',{}).items()},
              r['best'],methods['simulator'])
    if len(result)!=4:
        raise ValueError('incomplete campaign')
    print(totals)
    (out/'outcomes.json').write_text(json.dumps(dict(windows=result,capacity=totals),indent=2)+'\n')

if __name__=='__main__':
    main(Path(sys.argv[1]))
