"""External KVT1 to native PD arrivals, fixed ceilings and retirement-only replies."""
from pathlib import Path
from collections import defaultdict

# Adapted from G/R3/convert.py and G/R3/audit_study.py.
import csv
import json
import shutil
import struct

def read_kvt(path,start,n):
    with path.open('rb') as f:
        magic,apc,pages,count=struct.unpack('<4siii',f.read(16))
        if magic!=b'KVT1' or apc!=1:
            raise ValueError('expected external KVT1, page size 16, APC')
        widths=struct.unpack(f'<{count}i',f.read(4*count))
        if sum(widths)!=pages or min(widths,default=1)<1:
            raise ValueError('inconsistent KVT page dictionary')
        total,=struct.unpack('<i',f.read(4))
        if start<0 or n<1 or start+n>total:
            raise ValueError('invalid trace interval')
        for row in range(start+n):
            t,p,d,parent,edges,runs=struct.unpack('<q5i',f.read(28))
            if parent!=-1 or edges or runs<0:
                raise ValueError('requires external trace without dependencies')
            keys=struct.unpack(f'<{runs}i',f.read(4*runs))
            if row<start: continue
            visible=[]
            used=0
            for k in keys:
                if k<0 or k>=count: raise ValueError('invalid KVT key')
                used+=widths[k]
                if used*16>p: break
                visible.append((k,widths[k]))
            yield row,t,p,d,visible

def prefill(p):
    return 10000*((p+32767)//32768)+1000*p+p*(p+1)//2

def solo(p,d):
    pre=prefill(p)
    if d==1: return pre
    dma=10000+50000*((p+15)//16)
    return pre+dma+(d-1)*(11000+p)+(d-1)*d//2

def convert(path,out,start,n,digest,ceiling=4097):
    rows=list(read_kvt(path,start,n))
    base=rows[0][1]
    labels={}
    paths=[]
    observed=[]
    pd=['1 1 0 1']
    flow=['1']
    steps=[]
    for i,(source,t,p,d,segments) in enumerate(rows):
        if not 1<=p<=16384*16 or not 1<=d<=ceiling or (i and t<rows[i-1][1]):
            raise ValueError(f'KVT row {source} exceeds P capacity, output ceiling or chronological order')
        keys=[labels.setdefault(segment,len(labels)) for segment in segments]
        # The P callback, never a template shape, reveals an observed one-token stop.
        paths.append((p,ceiling,keys))
        observed.append((i,source,t,t-base,p,d,sum(w for k,w in segments)))
        pd.append(f'{i} -1 {t-base} {p} {ceiling}')
        due=2*solo(p,d)
        flow.extend([f'task {n+i} {i} 0 0',f'tool {i} 0 2000000 -1 0',
                     f'slo {i} {n+i} {due} {due+10000000}'])
        if d==1:
            steps.append(f'plan {i} 0 4 2 1000000 714 {source+10000}')
            continue
        steps.append(f'plan {i} 0 4 2 0 714 {source+10000}')
        left=d-1
        while left:
            width=min(4,ceiling-d+left)
            emit=min(left,3)
            left-=emit
            steps.append(f'reply {i} 0 {min(2,width)} {emit if not left else 0}')
    for i in range(n):
        pd.append(f'{n+i} {i} 0 32 2')
        paths.append((32,2,[]))
    out.mkdir(parents=True)
    with (out/'observed.csv').open('x',newline='') as f:
        w=csv.writer(f)
        w.writerow('id source_index original_kvt_ns arrival_ns prompt actual_output full_shared_pages'.split())
        w.writerows(observed)
    sizes=[w for k,w in labels]
    with (out/'templates.kvt').open('xb') as f:
        f.write(struct.pack('<4siii',b'KVT1',1,sum(sizes),len(sizes)))
        f.write(struct.pack(f'<{len(sizes)+1}i',*sizes,len(paths)))
        for p,limit,keys in paths:
            f.write(struct.pack(f'<q5i{len(keys)}i',0,p,limit,-1,0,len(keys),*keys))
    for name,lines in [('jobs.pd',pd),('rules.flow',flow),('retire.steps',steps)]:
        (out/name).write_text('\n'.join(lines)+'\n',encoding='ascii',newline='\n')
    (out/'source.json').write_text(json.dumps(dict(input=path.name,sha256=digest(path),
        offset=start,count=n,source_fields=['arrival offset','prompt','output','full KVT prefix segments'],
        synthetic=['width and acceptance','token labels','tool','child','joint deadlines','cluster and price'],
        base_requests=0,external_slo={"mode":"offline_length"},
        bindings_sha256={field:digest(out/name) for field,name in
                         (("templates","templates.kvt"),("jobs","jobs.pd"),("observed","observed.csv"))},
        ceiling=ceiling,requires_first_token_callback=any(row[3]==1 for row in rows)),indent=2))
    print(out.name,n,'roots',len(paths),'templates',len(sizes),'distinct segments',len(steps),'lines of feedback')

def study(out,plugin,draft_ns,guard=None):
    """Add a portable study.py input using the same two-P cluster and online policy."""
    shutil.copyfile(Path(__file__).parent/'studies/balanced.cfg',out/'cluster.cfg')
    spec=dict(common=dict(templates='templates.kvt',cluster='cluster.cfg',host_pages=2048,
                jobs='jobs.pd',rules='rules.flow',steps='retire.steps',draft_ns=draft_ns),
              runs=dict(least={}),provenance=dict(source="source.json",observed="observed.csv"))
    if plugin:
        route='tail'+plugin.suffix
        shutil.copyfile(plugin,out/route)
        spec['runs']['tail']=dict(online=['so:'+route,0,0])
    if guard:
        name='guard'+guard.suffix
        shutil.copyfile(guard,out/name)
        spec['runs']['guard']=dict(online=['so:'+name,0,0])
    (out/'study.json').write_text(json.dumps(spec,indent=2)+'\n',encoding='ascii')

def table(root,name):
    with (root/(name+'.csv')).open(newline='') as f:
        return [{k:int(v) if v.lstrip('-').isdigit() else v for k,v in row.items()}
                for row in csv.DictReader(f)]

def inspect(base,mode,trace,draft):
    raw=base/'results'/mode
    n=len(trace)
    jobs=table(raw,'dispatches')
    nodes={m['id']:m for m in table(raw,'nodes')}
    models={m['id']:m for m in table(raw,'models')}
    assert len(jobs)==len(models)==len(nodes)==2*n
    assert all(e['result']=='success' for e in nodes.values())
    tails=[0,0]
    counts=[0,0]
    for event in table(raw,'timeline'):
        p=event['p']
        if event['event']=='unlock':
            counts[p]-=1
            assert counts[p]>=0
        if event['event']!='dispatch': continue
        j=jobs[event['dispatch_id']]
        t=event['time_ns']
        assert (j['id'],j['actual_p'],j['arrival_ns'])==(event['id'],p,t)
        loads=counts if mode=='least' else [max(x,t) for x in tails]
        expected=1 if mode=='guard' and j['prompt']>=8192 else int(loads[1]<loads[0])
        assert p==expected,(mode,j,loads)
        tails[p]=max(tails[p],t)+prefill(j['prompt'])
        counts[p]+=1
    assert counts==[0,0]
    stats,=table(raw,'selector')
    assert stats['plugin_queries']==(0 if mode=='least' else len(jobs))
    for r in trace:
        m=models[r['id']]
        assert (m['arrival_ns'],m['generated'])==(r['arrival_ns'],r['actual_output'])
        assert jobs[m['dispatch_id']]['prompt']==r['prompt']
    groups=defaultdict(list)
    for g in table(raw,'grants'): groups[g['round']].append(g)
    p_totals=defaultdict(int)
    p_time=defaultdict(int)
    for r in table(raw,'rounds'):
        amount=10000
        for g in groups[r['round']]:
            q=g['tokens']
            i=jobs[g['id']]['id']
            amount+=1000*q+q*(2*g['past']+q+1)//2
            if r['stage']=='P':
                assert g['past']==p_totals[i]
                assert q==min(32768,nodes[i]['prompt']-p_totals[i])
                p_totals[i]+=q
                p_time[i]+=r['ns']
            elif i<n: amount+=draft*q
        assert r['ns']==amount,(r,amount)
    for i,node in nodes.items():
        assert (p_totals[i],p_time[i])==(node['prompt'],prefill(node['prompt']))
    generated=table(raw,'generation')
    assert len(generated)==len(jobs)
    for g in generated:
        i=g['id']
        nout=models[i]['generated']
        assert g['generated']==nout and g['returned']==g['verified']-nout+1
        if i<n:
            left=nout-1
            v=0
            for offset in range(0,left,3): v+=min(4,4096-offset)
            assert g['verified']==v
        else: assert nout==2 and g['verified']==1
    seq=defaultdict(list)
    for e in table(raw,'step_tokens'):
        i=jobs[e['dispatch_id']]['id']
        seq[i].append((e['kv_input'],e['output']))
    for i,m in models.items(): assert len(seq[i])==m['generated']-1
    wait=free=0
    calls=table(raw,'tools')
    assert len(calls)==n
    for u in calls:
        i=u['id']
        assert u['submit_ns']==models[i]['finish_ns']
        assert u['start_ns']==max(free,u['submit_ns'])
        free=u['start_ns']+2000000
        assert u['end_ns']==free==models[n+i]['arrival_ns']
        wait+=u['wait_ns']
    chains={}
    for s in table(raw,'slo'):
        i=s['root']
        end=nodes[i+n]['end_ns']-trace[i]['arrival_ns']
        model=models[i]['finish_ns']-trace[i]['arrival_ns']
        due=2*solo(trace[i]['prompt'],trace[i]['actual_output'])
        joint=int(model<=due and end<=due+10000000)
        assert (s['terminal'],s['model_limit_ns'],s['end_limit_ns'],s['joint_ok'])==(i+n,due,due+10000000,joint)
        chains[i]=(model,end,joint)
    assert len(chains)==n
    info=dict(joint=sum(r[2] for r in chains.values()),p90=sorted(r[1] for r in chains.values())[(9*n-1)//10],
              drain=max(r['end_ns'] for r in nodes.values()),wait=wait,
              verified=sum(g['verified'] for g in generated),wasted=sum(g['returned'] for g in generated))
    return info,chains,dict(seq)

def compare(inputs,studies,digest):
    from study import Results,read_json
    if not __debug__: raise ValueError('audit needs assertions enabled')
    records=[]
    common=None
    for result in studies:
        run=Results(result)
        if not run.complete:
            raise ValueError("finish the KVT study before auditing")
        spec=read_json(result/"study.json")
        manifest=read_json(result/"manifest.json")
        provenance=spec["provenance"]
        for field,name in (("source","source.json"),("observed","observed.csv")):
            if field not in provenance or digest(result/provenance[field])!=digest(inputs/name):
                raise ValueError(f"missing or changed KVT binding: {name}")
        source=read_json(result/provenance["source"])
        with (result/provenance["observed"]).open(encoding="utf-8",newline="") as f:
            trace=[{k:int(v) for k,v in row.items()} for row in csv.DictReader(f)]
        if len(trace)!=source["count"] or any((r["id"],r["source_index"])!=(i,source["offset"]+i)
                                               for i,r in enumerate(trace)):
            raise ValueError("KVT identity differs from the imported interval")
        for mode,c in spec['runs'].items():
            if mode not in ('least','tail','guard'):
                raise ValueError('audit applies only to the original KVT policy study')
            assert manifest['jobs'][mode]['exit']==0
            for field,name in [('jobs','jobs.pd'),('rules','rules.flow'),('templates','templates.kvt'),
                               ('steps','retire.steps'),('cluster','cluster.cfg')]:
                assert digest(result/c[field])==digest(inputs/name)
            config=(manifest['binary_sha256'],c['draft_ns'])
            info,chains,seq=inspect(result,mode,trace,c['draft_ns'])
            if common is None:
                assert mode=='least'
                common=(config,seq)
                baseline=chains
            assert (config,seq)==common
            hurt=lambda k:[i for i in sorted(chains) if chains[i][k]>baseline[i][k]]
            print(inputs.name,mode,info,'ok',[i for i,r in chains.items() if r[2]],
                  'model slower',hurt(0),'end slower',hurt(1))
            for i,(model,end,ok) in sorted(chains.items()):
                records.append(dict(mode=mode,id=i,source_index=trace[i]['source_index'],model_ns=model,
                    chain_ns=end,joint=ok,model_delta_ns=model-baseline[i][0],chain_delta_ns=end-baseline[i][1]))
        if manifest!=read_json(result/"manifest.json"):
            raise ValueError("changed KVT study during audit")
    return records
