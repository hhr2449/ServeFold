"""Answer many individual or separate p90 constraints for one fixed workload."""
from argparse import ArgumentParser
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import json,subprocess,sys
if __name__=='__main__':sys.path.insert(0,str(Path(__file__).resolve().parent))
from cluster import pool
from workload import digest
from explore22 import budget,number,HOUR,ROOT

def decisions(receipt,configs,queries,tp,price):
    n=receipt['n']
    if receipt['tp']!=tp or receipt['allowance']!=n//10:raise ValueError("inconsistent tariff or rank")
    proofs={w['ordinal']:w for w in receipt['witness']}
    width=len(queries)
    wins=[{} for _ in queries]
    for i,((name,workers,theta),src) in enumerate(zip(configs,receipt['source'],strict=True)):
        w=proofs[src]
        used=w['active']
        lo,hi=w['tight' if len(workers)==used else 'spare']
        if (not 0<=src<=i or receipt['source'][src]!=src or used>len(workers)
            or not 0<=w['done']<=w['sent']<=n or not lo<=theta<=hi
            or workers[:used]!=configs[src][1][:used] or len(w['misses'])!=width):
            raise ValueError("invalid witness coverage")
        cards=tp*len(workers)
        bill=cards*w['span_ns']
        for j,(_,t,e,g,cap,joint) in enumerate(queries):
            x,y,u=w['misses'][j]
            if not 0<=max(x,y)<=u<=min(x+y,w['done']):raise ValueError("invalid joint count")
            if cards<=g and bill<=cap and (u if joint else max(x,y))<=n//10:
                if w['done']!=n:raise ValueError("incomplete accepting execution")
                wins[j][name]=bill
    out={}
    for (label,t,e,g,cap,joint),ok,answer in zip(queries,wins,receipt['answers'],strict=True):
        best=min(ok.values(),default=None)
        ties=[i for i,(k,_,_) in enumerate(configs) if k in ok and ok[k]==best]
        verdicts=''.join('1' if k in ok else '0' for k,_,_ in configs)
        first=verdicts.find('1') if ok else None
        if answer!=dict(verdicts=verdicts,first=first,min_gpu_ns=best,ties=ties):
            raise ValueError("chosen pools disagree with witnesses")
        out[label]=dict(criterion='joint' if joint else 'separate',ttft_ns=t,e2e_ns=e,
                        max_gpus=g,max_gpu_ns=cap,feasible=list(ok),first=next(iter(ok),None),
                        min_gpu_ns=best,cost=str(best*price/HOUR) if ok else None,
                        status='infeasible' if not ok else 'tie' if len(ties)>1 else 'optimal',
                        ties=[configs[i][0] for i in ties])
    return out

def run(config,out):
    config=Path(config).resolve()
    cfg=json.loads(config.read_bytes(),parse_float=Decimal)
    if cfg.keys()-{'trace','clock','period_ns','delay_ns','tp','pools','queries','gpu_hour_cost',
                   'method','index_bytes'}:raise ValueError("unexpected option")
    tp=number(cfg['tp'],'tp',2147483647)
    price=Fraction(str(cfg['gpu_hour_cost']))
    if not tp or price<=0:raise ValueError("positive TP and price required")
    pools=[]
    for key,c in cfg['pools'].items():
        if 'price' in c:raise ValueError("only KV affinity is supported")
        w=pool(c)
        for row in w:
            if row[3]==0:row[3]=2147483647
        pools.append((key,w,number(c.get('affinity',2147483647),'affinity',2147483647)))
    queries=[]
    for name,q in cfg['queries'].items():
        if q.keys()-{'ttft_ns','e2e_ns','criterion','budget'}:raise ValueError("unexpected query option")
        if q['criterion'] not in ('joint','separate'):raise ValueError("unknown per-request criterion")
        g,s=budget(q['budget'],price)
        queries.append((name,number(q['ttft_ns'],'ttft_ns'),number(q['e2e_ns'],'e2e_ns'),
                        g,s,int(q['criterion']=='joint')))
    if not pools or not 1<=len(queries)<=4096:raise ValueError("need pools and 1..4096 queries")
    base=config.parent
    binary=ROOT/'bin/servefold-pick'
    trace=(base/cfg['trace']).resolve()
    clock=cfg['clock']
    identity=dict(config=digest(config),native=digest(binary),trace=digest(trace),sdk=digest(Path(__file__)))
    if clock not in ('position','stages'):
        head=''
        if clock.startswith('@'):
            head,clock=clock.split(':',1)
            if head not in ('@offline','@replay-offline'):raise ValueError("unsupported clock")
            head+=':'
        path=(base/clock).resolve()
        clock=head+str(path)
        identity['clock']=digest(path)
    mode=cfg.get('method','tiles')
    period,delay=(number(cfg[k],k) for k in ('period_ns','delay_ns'))
    memory=number(cfg.get('index_bytes',8388608),'index_bytes')
    out=Path(out)
    out.mkdir(parents=True)
    data=[str(len(pools))]
    for _,w,u in pools:
        data.append(f'{len(w)} '+' '.join(str(v) for worker in w for v in worker)+f' {u}')
    data.append(str(len(queries)))
    data.extend(' '.join(map(str,q[1:])) for q in queries)
    body=out/'native.in'
    body.write_text('\n'.join(data)+'\n')
    cmd=list(map(str,[binary,trace,clock,mode,period,delay,tp,memory,'multi']))
    if mode in ('pairs','tails'):cmd+=['--index22',str(out/'times.bin')]
    with body.open('rb') as stdin,(out/'native.json').open('xb') as stdout,(out/'native.err').open('xb') as stderr:
        p=subprocess.run(cmd,stdin=stdin,stdout=stdout,stderr=stderr)
    if p.returncode:raise ValueError((out/'native.err').read_text().strip())
    receipt=json.loads((out/'native.json').read_bytes())
    decisions_by_name=decisions(receipt,pools,queries,tp,price)
    identity.update(body=digest(body),receipt=digest(out/'native.json'))
    if mode in ('pairs','tails'):
        if any(w['done']!=receipt['n'] for w in receipt['witness']):raise ValueError("incomplete index")
        identity['times']=digest(out/'times.bin')
    answer=dict(schema='ServeFold.budgets/1',inputs=identity,command=cmd,queries=decisions_by_name,
                n=receipt['n'],executions=receipt['executions'],method=receipt['actual'],
                index_bytes=receipt['index_bytes'],tp=tp,gpu_hour_cost=str(price),
                pools=[(name,len(w)) for name,w,_ in pools])
    with (out/'result.json').open('x') as f:json.dump(answer,f,indent=1)
    return answer

def cli(argv):
    p=ArgumentParser(description=__doc__)
    p.add_argument('--config',required=True)
    p.add_argument('--out',required=True)
    ns=p.parse_args(argv)
    answer=run(ns.config,ns.out)
    print(json.dumps(dict(output=str(Path(ns.out)/'result.json'),queries=len(answer['queries']),
                          executions=answer['executions'],method=answer['method'])))
    return 0
if __name__=='__main__':sys.exit(cli(sys.argv[1:]))
