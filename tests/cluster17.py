"""Exercise causality and replay assigned subsequences in the detailed single-pool engine."""
import csv, hashlib, itertools, json, random, struct, subprocess, sys, tempfile
from pathlib import Path

root=Path(__file__).resolve().parents[1]
exe=root/'bin/servefold-cluster'
single=root/'bin/servefold-H'
rng=random.Random(913771)
calls=0
LIMIT=2**63-1

def write(path,rows,apc,widths):
    with path.open('wb') as f:
        f.write(struct.pack('<4siii',b'KVT1',apc,sum(widths),len(widths)))
        f.write(struct.pack(f'<{len(widths)+1}i',*widths,len(rows)))
        for t,p,d,keys in rows:
            f.write(struct.pack(f'<qiiiii{len(keys)}i',t,p,d,-1,0,len(keys),*keys))


def invoke(cmd,payload=''):
    global calls
    calls+=1
    run=subprocess.run(list(map(str,cmd)),capture_output=True,input=payload,text=True)
    if run.returncode:raise RuntimeError((cmd,run.stderr[-600:]))
    return run.stdout


def cluster(rows,config,route,engine,period=0,delay=0,admission=1,apc=1,widths=(),clock='stages'):
    path=tmp/'in.kvt'
    write(path,rows,apc,widths)
    dest=tmp/'rows.csv'
    owners=tmp/'owners'
    if route==1:owners.write_text(' '.join(str(i**2%len(config)) for i in range(len(rows))))
    args=[exe,path,apc,admission,clock,route,engine,period,delay,owners,dest]
    payload='1 '+str(len(config))+' '+' '.join(str(x) for c in config for x in c)+'\n'
    result=json.loads(invoke(args,payload))
    with dest.open() as f:
        next(f)
        data=sorted(tuple(map(int,r)) for r in csv.reader(f))
    assert [x[0] for x in data]==list(range(len(rows)))
    assert result['dynamic_bytes']==sum(result[k+'_bytes'] for k in ('request_state','request_index','cache_state','calendar'))
    return data,result


def independent(rows,config,route,reference,period=0,delay=0,admission=1,apc=1,widths=(),clock='stages'):
    # No router or time merging in this implementation. A keyless workload
    # also permits an independent assignment check using completion times.
    for j,(b,q,pages,chunk) in enumerate(config):
        want=[v for v in reference if v[1]==j]
        if not want:continue
        part=tmp/'subset.kvt'
        write(part,[rows[v[0]] for v in want],apc,widths)
        cmd=[single,part,tmp/'check',pages,1,1,b,q,apc,admission,0]
        if clock!='position':cmd+=[LIMIT,LIMIT,'fixed' if clock=='stages' else clock]
        if chunk:cmd+=['--chunk='+str(chunk)]
        invoke(cmd)
        with (tmp/f'check.{pages}.1.csv').open() as f:
            next(f)
            got=[tuple(map(int,r[1:])) for r in csv.reader(f)]
        assert got==[v[2:] for v in want],(j,route,next(((u,v) for u,v in zip(got,want) if u!=v[2:]),None))
    for i,r in enumerate(reference):
        if route==0:assert r[1]==i%len(config)
        if route==1:assert r[1]==i*i%len(config)
        if clock in ('position','stages') and (route in (2,4) or (route==5 and not widths)):
            t=max(0,r[2]-delay)
            if period:t=t//period*period
            debts=[0]*len(config)
            for k,j,send,admit,_,finish,*_ in reference[:i]:
                if finish>t or admit>=t:
                    debts[j]+=sum(rows[k][1:3])-1 if route==4 else 1
            assert r[1]==debts.index(min(debts)),(i,t,r,debts)


def verify(rows,config,route,**opts):
    data,stats=cluster(rows,config,route,'reference',**opts)
    independent(rows,config,route,data,**opts)
    contract=['done','delivered','p90_ttft_ns','p90_e2e_ns','finish_ns','drain_ns','busy_ns',
              'computed','preempt','hit_tokens','initial_hits','redo_tokens','steps','actors']
    engines=('scan','step','heap','simple','local','wheel','calendar','adaptive','dense','prefix')
    if route in (2,3,4):engines+=('index',)
    if route in (2,4) and opts.get('clock','stages') in ('stages','position'):
        engines+=('horizon',)
        if not opts.get('apc',1):engines+=('solo',)
    for engine in engines:
        actual,result=cluster(rows,config,route,engine,**opts)
        assert actual==data,(route,engine,next((x,y) for x,y in zip(data,actual) if x!=y))
        assert all(stats[k]==result[k] for k in contract),(engine,route,[(k,stats[k],result[k]) for k in contract if stats[k]!=result[k]])
    return stats


def check_append():
    randomizer=random.Random(180617)
    for n in range(18):
        t=0;rows=[]
        for i in range(171):
            t+=randomizer.choice([0,1,4999999,5000000,10000000,470000001]) if n%4 else 0
            rows.append((t,randomizer.choice([1,2,9,31,59,255,1112]),randomizer.choice([1,2,7,19]),()))
        route=[0,1,2,4][(n+n//4)%4] if n<16 else [2,4][n-16]
        cfg=[(4,4,320,0),(1,43,90,0),(7,160,530,160)]
        if n>=8:cfg=cfg*22
        opt=dict(apc=(n//2)%2,admission=n%2,delay=100000000 if n%3 else 0,period=50000000 if n%3 else 0)
        data,ref=cluster(rows,cfg,route,'reference',**opt)
        detail,result=cluster(rows,cfg,route,'append',**opt)
        assert data==detail,(n,next((x,y) for x,y in zip(data,detail) if x!=y))
        for key in ('actors','busy_ns','steps','p90_ttft_ns','p90_e2e_ns','computed','delivered'):
            assert result[key]==ref[key],(n,key)
        assert result['slots']<=sum(x[0] for x in cfg)


def witness():
    # Two histories with identical pending external rows. A common suffix
    # exposes a bit of online routing through either global p90.
    got=[]
    for d in ([1,2,2,2,3,3],[2,1,1,3,3,3]):
        arrivals=[0]*6+[1,2,3,4]+list(range(20,120,4))+[120]*5
        rows=[(t*5000000,1,n,()) for t,n in zip(arrivals,d+[3]*34,strict=True)]
        x=verify(rows,[(1,1,1,0)]*2,2)
        got.append((x['p90_ttft_ns']//5000000,x['p90_e2e_ns']//5000000))
    assert got==[(6,8),(5,7)],got
    return got


def run():
    check_append()
    count=preempt=hits=0
    for j in range(18):
        shared=j%3==0
        cfg=[(4,34,18,0),(7,53,25,0 if j%2 else 21),(8,64,28,16)]
        widths=[1,1,1,2,2] if shared else []
        rows=[]
        for i in range(113):
            t=(i//5)*(0,10000000,38000000,85000000)[j%4]
            p=rng.choice([48,64,95,127,191])
            d=rng.choice([1,2,9,31,59])
            keys=([0,1+i%2]+([3+i%2] if p>64 else [])) if shared else []
            rows.append((t,p,d,keys))
        route=(j//3+j%3)%6
        feedback=route>1
        apc=int(shared or j%2 or route==5)
        x=verify(rows,cfg,route,apc=apc,widths=widths,period=15000000 if feedback and j%2 else 0,
                 delay=19000000 if feedback and j%3!=2 else 0,admission=j%4,
                 clock='stages' if j%2 else 'position')
        count+=len(rows);preempt+=x['preempt'];hits+=x['hit_tokens']
    # Seal nonempty histories, then reopen at most one undecided tail
    # per actor, including a same-time arrival and stale observations.
    for route,clock in itertools.product([2,4],['stages','position']):
        cfg=[(3,33,16,17),(2,43,20,0),(3,61,13,16)]
        rows=[(i*250000000,47,8,()) for i in range(9)]+[(3000000000,115,18,())]*19
        for n in [9,len(rows)]:
            expected,oracle=cluster(rows[:n],cfg,route,'reference',apc=0,clock=clock,delay=25000000)
            detail,got=cluster(rows[:n],cfg,route,'solo',apc=0,clock=clock,delay=25000000)
            assert detail==expected and got['solo_done']==9 and got['handoff']==int(n>9)
            for key in ('actors','busy_ns','steps','p90_ttft_ns','p90_e2e_ns','computed'):
                assert got[key]==oracle[key],key
    table=root/'profiles/rtx4090-qwen3-8b.bin'
    for route in [2,4]:
        rows=[(i//4*23000000,191,31+(i%7),[0,1+i%2]) for i in range(115)]
        params=dict(clock=table,widths=(4,4,4),period=21000000,delay=13000000)
        cfg=[(8,384,30,0),(12,256,43,0)]
        data,ref=cluster(rows,cfg,route,'reference',**params)
        actual,result=cluster(rows,cfg,route,'horizon',**params)
        assert data==actual and result['actors']==ref['actors'] and result['preempt']>0
    # A router must not count a just-assigned zero-price delivery at the same instant.
    zero=tmp/'zero.bin'
    zero.write_bytes(bytes(8*(4+4097+64*4096)))
    verify([(LIMIT,1,3,())]*5,[(2,3,4,0)]*2,2,clock=zero)
    # A future, zero-price completion at the sample must stay invisible.
    profile=bytearray(zero.read_bytes())
    for off in (0,4+4097+1):struct.pack_into('<q',profile,8*off,1)
    zero.write_bytes(profile)
    for r,t,p in [(2,2,0),(4,5,2)]:
        y=verify([(0,1,3,()),(t,1,1,())],[(1,1,1,0)]*2,r,period=p,delay=p,clock=zero)
        assert y['actors'][1]['done']==1
    struct.pack_into('<q',profile,0,2**62)
    zero.write_bytes(profile)
    y=verify([(0,1,1,())]*2,[(1,1,1,0)]*2,2,clock=zero)
    assert y['busy_ns']==2**63
    print(json.dumps(dict(witness=witness(),cases=52,requests=count+91+4*(9+28)+18*171+230,grid_preemptions=preempt,
                     grid_hits=hits,calls=calls)))

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as d:
        tmp=Path(d)
        run()
