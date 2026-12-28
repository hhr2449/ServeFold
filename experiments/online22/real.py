"""Use a recorded synchronous two-worker run without handing future events to the selector."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import runpy
import tarfile

HERE=Path(__file__).resolve().parent
offer=runpy.run_path(str(HERE/'offer.py'))['offer']

def digest(p):
    return sha256(p.read_bytes()).hexdigest()

def load(p):
    return json.loads(p.read_bytes())

def write(p,data):
    with p.open('x') as f:
        json.dump(data,f,indent=2)
        f.write('\n')

def readback(a,key):
    with a.extractfile('results/'+key+'.json') as f:
        return json.load(f)

def cutview(task,z):
    pending=[set(),set()]
    hints=[{},{}]
    history=[]
    position=0
    fixed=task['kind']=='fixed'
    for i,r in enumerate(z['decisions']):
        while position<r['report_count']:
            when,j,stamp,visible,done=z['reports'][position]
            assert stamp<=when<=r['asof']
            for k in done:
                pending[j].remove(k)
            hints[j]=visible
            position+=1
        p=task['rows'][i][1]
        key=str(task['rows'][i][3])
        q=[len(s) for s in pending]
        h=[x.get(key,0) for x in hints]
        assert i==r['id'] and q==r['active'] and h==r['visible']
        if (fixed and i==task['cut']) or (not fixed and offer(p,q,h)['reason']=='candidate'):
            return dict(id=i,prompt=p,active=q,visible=h,history=history)
        j=r['actual']
        history.append([j,p,h[j]])
        pending[j].add(i)
    return None

def export(plan,archive,out):
    cases=load(plan)
    with tarfile.open(archive,'r:gz') as a:
        done=readback(a,'done')
        assert done['input']==digest(plan) and done['sources']['offer.py']==digest(HERE/'offer.py')
        views={}
        for key,c in cases.items():
            first='-pin'+str(c['order'][0]) if c['kind']=='fixed' else '-kv'
            views[key]=cutview(c,readback(a,key+first))
    write(out,dict(plan=digest(plan),archive=digest(archive),views=views))

def choose(views,out):
    # This process receives a single file containing only the prior dispatches
    # and one current prompt per case. The two methods share no outcome input.
    moves={}
    for case,v in load(views)['views'].items():
        if v is None:
            moves[case]=None
            continue
        q,h,p=v['active'],v['visible'],v['prompt']
        opts=offer(p,q,h)
        qtokens=[[],[]]
        for j,width,pages in v['history']:
            qtokens[j].append(max(1,width-16*pages))
        demand=[max(1,p-16*h[j])+sum(z[len(z)-q[j]:]) for j,z in enumerate(qtokens)]
        action=min(range(2),key=lambda j:(demand[j],j!=opts['base']))
        moves[case]=dict(id=v['id'],offer=opts,demand=demand,choice=action)
    write(out,dict(views=digest(views),program=digest(Path(__file__)),offer=digest(HERE/'offer.py'),moves=moves))
    print('sealed',digest(out))

def measured(workers,c,z,i):
    prefix=[]
    outcomes={}
    tick=z['decisions'][i]['sent']
    for j,w in enumerate(workers):
        assert w['base']==z['base'] and w['rows']==c['rows'] and w['pages']==c['cap']
        hit=Counter()
        live=set()
        frames=[]
        for f in w['frames']:
            if f['start']<=tick:
                frames.append([f['launch_free'],f['final_free'],f['batch'],f['preempt']] if f['end']<=tick else 'running')
            live.difference_update(f['preempt'])
            for k,n,context,_ in f['batch']:
                if k not in live:
                    hit[k]+=context
                live.add(k)
        prefix.append([frames,[int(k) for k,r in w['records'].items() if r['enqueue']<=tick]])
        for key,r in w['records'].items():
            k=int(key)
            assert k not in outcomes and z['decisions'][k]['actual']==j
            planned=z['base']+c['rows'][k][0]
            t=r['response'][0]-planned
            e=r['response'][-1]-planned
            outcomes[k]=dict(loc=j,first=t,end=e,hit=hit[k],good=t<=900000000 and e<=1400000000)
    n=len(c['rows'])
    assert sorted(outcomes)==list(range(n))
    finish=sorted(x['end'] for x in outcomes.values())
    passing={k for k,x in outcomes.items() if x['good']}
    return dict(people=outcomes,prefix=prefix,good=passing,eligible=len(passing)*10>=9*n,
                rank=(-len(passing),finish[(9*n-1)//10],sum(finish)))

def measure(plan,archive,views,sealed,out):
    v,s=load(views),load(sealed)
    assert (digest(plan),digest(archive),digest(views))==(v['plan'],v['archive'],s['views'])
    assert s['program']==digest(Path(__file__)) and s['offer']==digest(HERE/'offer.py')
    results={}
    counts=Counter()
    with tarfile.open(archive,'r:gz') as a:
        aliases=readback(a,'done')['aliases']
        for key,c in load(plan).items():
            move=s['moves'][key]
            if not move:
                results[key]=dict(status='not_triggered')
                continue
            base=move['offer']['base']
            other=1-base
            cut=move['id']
            arms={}
            logs={}
            for j in (0,1):
                name=key+('-pin'+str(j) if c['kind']=='fixed' else '-kv' if j==base else '-alt')
                z=logs[j]=readback(a,name)
                assert z['decisions'][cut]['actual']==j
                arms[j]=measured([readback(a,name+'-'+alias) for alias in aliases],c,z,cut)
            x,y=arms[base],arms[other]
            same=all(cutview(c,z)==v['views'][key] for z in logs.values())
            physical=x['prefix']==y['prefix'] and logs[0]['decisions'][cut]['report_count']==logs[1]['decisions'][cut]['report_count']
            first=all(z['lock'] and z['lock']['id']==cut for z in logs.values())
            strict=same and physical and (first or c['kind']=='fixed')
            target=move['choice']
            winner=min((base,other),key=lambda j:arms[j]['rank'])
            eligible=[arms[j]['eligible'] for j in (0,1)]
            policy='unpaired' if not strict else 'neither' if not any(eligible) else 'passed' if eligible[target] else 'miss'
            counts[policy]+=1
            if strict:
                counts['aligned']+=1
                counts['exact']+=int(arms[target]['rank']==arms[winner]['rank'])
            revised=[i for i in range(cut+1,len(c['rows'])) if x['people'][i]['loc']!=y['people'][i]['loc']]
            diff={i:[x['people'][i],y['people'][i]] for i in sorted({cut}|(x['good']^y['good']))}
            results[key]=dict(kind=c['kind'],cut=cut,base=base,choice=target,strict=strict,first=first,
                              snapshot=same,physical=physical,better=winner if strict else None,
                              outcome=policy,eligible=eligible,ranks=[arms[j]['rank'] for j in (0,1)],
                              lost=sorted(x['good']-y['good']),recovered=sorted(y['good']-x['good']),
                              changed_route=revised,people_base_then_alt=diff)
            print(key,policy,cut,target,results[key]['better'],len(x['good']),len(y['good']))
    write(out,dict(seal=digest(sealed),counts=dict(counts),windows=results))
    print(counts)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    modes=parser.add_subparsers(dest='mode',required=True)
    for func,args in [(export,'plan archive out'),(choose,'views out'),(measure,'plan archive views sealed out')]:
        sub=modes.add_parser(func.__name__)
        for key in args.split():
            sub.add_argument(key,type=Path)
    values=vars(parser.parse_args())
    action=values.pop('mode')
    {'export':export,'choose':choose,'measure':measure}[action](**values)
