"""Pre-seal planned arrivals. Score actual feedback, fixed maps and free routes separately."""
import sys, csv, json, subprocess
from pathlib import Path
from cases20 import workload, tokens
from estimate20 import digest, pack, stamp, store, metrics, real_records, unpack, diff
import hashlib

def simulate(exe,clock,out,name,rows,cap,policy,target=None,owners=None):
    d=out/name
    d.mkdir()
    path=d/'input.kvt'
    pack(path,rows)
    grid='1 2 '+f'12 384 {cap} 0 '*2+'\n'
    code=dict(least=2,rr=0,kv=5)[policy]
    if owners is None:
        args=[code,'reference',0,0,'-',d/'requests.csv','--online20','builtin',d/'decisions.csv',
              '-' if target is None else '2:'+str(target),d/'events.csv']
    else:
        (d/'map').write_text('\n'.join(map(str,owners))+'\n')
        args=[1,'reference',0,0,d/'map',d/'requests.csv']
    cmd=[exe,path,1,1,clock,*args]
    z=subprocess.run(list(map(str,cmd)),input=grid,capture_output=True,text=True)
    if z.returncode:raise RuntimeError(z.stderr)
    rec={};dest=[None]*len(rows)
    with (d/'requests.csv').open() as f:
        next(f)
        for i,j,*r in csv.reader(f):
            rec[int(i)]=list(map(int,r))
            dest[int(i)]=int(j)
    if owners is not None:assert dest==owners
    return dict(meta=json.loads(z.stdout),metrics=metrics(rec,rows),owners=dest,records=rec)

def forecast(exe,table,out):
    out.mkdir()
    plan={}
    for stress,cap in [(False,288),(True,144)]:
        rows=workload(7,stress)
        for p in ('least','rr','kv'):
            name=f'{cap}-{p}'
            plan[name]=simulate(exe,table,out,name,rows,cap,p)
        if stress:
            for j in (0,1):
                name=f'{cap}-changed-{j}'
                plan[name]=simulate(exe,table,out,name,rows,cap,'least',j)
    store(out/'forecast.json',plan)
    store(out/'seal.json',dict(utc=stamp(),exe=digest(exe),table=digest(table),
          plan=digest(out/'forecast.json'),files={str(f.relative_to(out)):digest(f) for f in out.glob('*/*')},
          source={f:digest(f) for f in ['dual_eval20.py','dual20.py','worker20.py','cases20.py']}))
    print(stamp(),digest(out/'seal.json'))
    for name,w in plan.items():print(name,w['metrics']['ttft90'],w['metrics']['e2e90'],w['owners'][:8])

def overlap(a,b):
    i=j=total=0
    while i<len(a) and j<len(b):
        t=a[i];u=b[j]
        total+=max(0,min(t['end'],u['end'])-max(t['start'],u['start']))
        if t['end']<u['end']:i+=1
        else:j+=1
    return total

def evaluate(exe,table,sealed,archive,out):
    out.mkdir()
    data=unpack(archive)
    aliases=data['done']['aliases']
    assert len(set(aliases))==2
    meta=[data['meta-'+a] for a in aliases]
    assert all(m['uuid_match'] and m['device_count']==1 for m in meta)
    assert len(set(m['pid'] for m in meta))==2
    plan=json.loads((sealed/'forecast.json').read_text())
    signed=json.loads((sealed/'seal.json').read_text())
    assert (signed['exe'],signed['table'],signed['plan'])==(digest(exe),digest(table),digest(sealed/'forecast.json'))
    result={}
    for name,x in data.items():
        if not isinstance(x,dict) or 'decisions' not in x:continue
        left,right=[data[name+'-'+a] for a in aliases]
        rows=workload(7,x['pages']==144)
        assert left['rows']==right['rows']==rows
        r=real_records(left);s=real_records(right)
        assert not r.keys()&s.keys() and len(r)+len(s)==len(rows)
        true=metrics(r|s,rows)
        targets=[]
        feedback=[]
        for i,d in enumerate(x['decisions']):
            assert d['id']==i and d['actual']==int(i in s)
            assert d['token_digest']==hashlib.sha256(json.dumps(tokens(i,rows[i][1],rows[i][3])).encode()).hexdigest()
            assert max(d['sample'])<=d['sent']<=d['returned']
            expected=[0,0]
            for k,j in enumerate(targets):
                if (left,right)[j]['records'][str(k)]['response'][-1]>d['sample'][j]:expected[j]+=1
            assert expected==d['active']
            p=x['policy']
            def choose(vis,load):
                if p=='rr':return i%2
                return min(range(2),key=lambda j:(-vis[j] if p=='kv' else 0,load[j]))
            assert choose(d['visible'],expected)==d['proposed']
            if choose([0,0],[targets.count(0),targets.count(1)])!=d['proposed']:feedback.append(i)
            targets.append(d['actual'])
        assert len(targets)==len(rows)
        fixed=simulate(exe,table,out,name,rows,x['pages'],x['policy'],owners=targets)
        free=plan[name+('-'+str(x['override']) if x['override'] is not None else '')]
        ov=overlap(left['frames'],right['frames'])
        def details(w):
            return dict(n=len(w['records']),steps=len(w['frames']),busy_ns=sum(f['end']-f['start'] for f in w['frames']),
                        peak_alloc=w['peak_alloc'],preempt=sum(len(f['preempt']) for f in w['frames']))
        result[name]=dict(measured=true,free=free['metrics'],fixed=fixed['metrics'],route_diff=diff(targets,free['owners']),
                          mismatches=sum(a!=b for a,b in zip(targets,free['owners'])),feedback_ids=feedback,
                          completion_overlap_ns=ov,loads=[details(left),details(right)],owners=targets,
                          max_lateness_ns=max(d['sent']-d['planned'] for d in x['decisions']),actual_records=r|s)
        print(name,'overlap_ms',round(ov/1e6,3),'feedback',feedback[:4],'ms',round(true['e2e90']/1e6,2),'route misses',result[name]['mismatches'])
    a=result['144-least']['owners'];b=result['144-changed']['owners']
    print('changed',[(i,x,y) for i,(x,y) in enumerate(zip(a,b)) if x!=y])
    store(out/'report.json',dict(devices=meta,archive=digest(archive),seal=digest(sealed/'seal.json'),results=result))
if __name__=='__main__':
    if sys.argv[1]=='seal':forecast(*map(Path,sys.argv[2:]))
    else:evaluate(*map(Path,sys.argv[2:]))
