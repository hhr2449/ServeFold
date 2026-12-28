"""One fixed trace and two p90 limits, many exact static-fleet budgets."""
from argparse import ArgumentParser
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys

if __name__=='__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))
from cluster import pool
from workload import digest

ROOT=Path(__file__).resolve().parents[1]
MAX=(1<<63)-1
HOUR=3600000000000

def number(x,key,high=MAX):
    if type(x) is not int or not 0<=x<=high:raise ValueError(key+" must be a nonnegative integer within range")
    return x

def budget(item,price):
    if not item or item.keys()-{'max_gpus','max_gpu_ns','max_cost'}:raise ValueError("invalid static fleet budget")
    gpus=number(item.get('max_gpus',MAX),'max_gpus')
    caps=[]
    if 'max_gpu_ns' in item:caps.append(number(item['max_gpu_ns'],'max_gpu_ns'))
    if 'max_cost' in item:
        cost=Fraction(str(item['max_cost']))
        if cost<0:raise ValueError("negative cost")
        caps.append(cost*HOUR//price)
    if not caps or min(caps)>MAX:raise ValueError("need max_gpu_ns or an equivalent signed 64-bit spending cap")
    return gpus,min(caps)

def explain(receipt,cells,tp,cap,allowed):
    # Check coverage and recompute *each target's* bill even for source hits.
    bills=receipt['lease']
    n=receipt['n']
    if (bills['tp'],bills['max_gpu_ns'],receipt['searched'],receipt['allowance'])!=(tp,cap,len(cells),n//10):
        raise ValueError("different budget or population")
    if bills.get('pool_gpu_ns',[cap]*len(cells))!=allowed:
        raise ValueError("different per-pool spending limits")
    proofs={w[0]:(w,span) for w,span in zip(receipt['witness'],bills['span_ns'],strict=True)}
    src=receipt['source']
    for i,((name,workers,limit),j,bit) in enumerate(zip(cells,src,receipt['verdicts'],strict=True)):
        w,span=proofs[j]
        _,sent,done,t,e,m,lo,hi,sp,sq=w
        bands=(lo,hi) if m==len(workers) else (sp,sq)
        if (not 0<=j<=i or src[j]!=j or not 0<=done<=sent<=n or m>len(workers)
            or workers[:m]!=cells[j][1][:m] or not bands[0]<=limit<=bands[1]):
            raise ValueError(f"bad proof coverage for {name}")
        if sent==0 and e>n//10 and max(receipt['floor'])<=n//10:
            if sum(v[0] for v in workers)>receipt['pressure']['slots']:
                raise ValueError("pressure certificate outside proven capacity")
        cards=tp*len(workers)
        charge=span*cards
        latency_failed=max(t,e)>n//10
        ok=not latency_failed and charge<=allowed[i]
        if bit!=str(int(ok)) or (ok and done!=n):raise ValueError(f"unclosed budget cell {name}")
        yield dict(name=name,source=cells[j][0],gpus=cards,completed=done,max_gpu_ns=allowed[i],
                   gpu_ns=charge if done==n else None,lower_gpu_ns=charge,
                   result='slo' if latency_failed else ('within' if ok else 'lease'))

def run(config,out):
    config=Path(config).resolve()
    base=config.parent
    obj=json.loads(config.read_bytes(),parse_float=Decimal)
    if obj.keys()-{'trace','clock','period_ns','delay_ns','ttft_ns','e2e_ns','tp','gpu_hour_cost',
                  'pools','budgets','method'}:
        raise ValueError("unexpected option")
    price=Fraction(str(obj['gpu_hour_cost']))
    tp=number(obj['tp'],'tp',(1<<31)-1)
    if price<=0 or not tp:raise ValueError("positive TP and GPU hour price required")
    limits={key:budget(row,price) for key,row in obj['budgets'].items()}
    if not limits or not obj['pools']:raise ValueError("need budgets and pools")
    cap=max(value for _,value in limits.values())
    cards=max(g for g,_ in limits.values())
    cells=[]
    excluded=[]
    for key,cfg in obj['pools'].items():
        if 'price' in cfg:raise ValueError("only affinity routing supported")
        workers=pool(cfg)
        # grid22 maps the default chunk to INT_MAX before testing prefix equality.
        for worker in workers:
            if worker[3]==0:worker[3]=2147483647
        limit=number(cfg.get('affinity',2147483647),'affinity',2147483647)
        if len(workers)*tp>cards:excluded.append(key)
        else:cells.append((key,workers,limit))
    binary=ROOT/'bin/servefold-pick'
    trace=(base/obj['trace']).resolve()
    clock=obj['clock']
    inputs={'config':digest(config),'native':digest(binary),'trace':digest(trace)}
    if clock not in ('position','stages'):
        mode=''
        if clock.startswith('@'):
            head,tail=clock.split(':',1)
            if head not in ('@offline','@replay-offline'):raise ValueError("unsupported price source")
            mode=head+':';clock=tail
        file=(base/clock).resolve()
        inputs['clock']=digest(file)
        clock=mode+str(file)
    out=Path(out)
    out.mkdir(parents=True)
    rows=[]
    if cells:
        # Each width has its own maximum spend among eligible budgets.
        widths={len(w) for _,w,_ in cells}
        spend={m:max(s for g,s in limits.values() if g>=tp*m) for m in widths}
        allowed=[spend[len(w)] for _,w,_ in cells]
        joint=any(c<cap for c in allowed)
        body=str(len(cells))+'\n'+''.join(str(len(w))+' '+' '.join(str(u) for v in w for u in v)
                                           +' '+str(t)+(f' {a}' if joint else '')+'\n'
                                           for (_,w,t),a in zip(cells,allowed))
        (out/'grid.txt').write_text(body)
        cmd=list(map(str,[binary,trace,clock,obj.get('method','stop'),
                *(number(obj[k],k) for k in ('period_ns','delay_ns','ttft_ns','e2e_ns')),'all',
                '--pool-lease22' if joint else '--lease22',tp,cap]))
        with (out/'native.json').open('xb') as stdout,(out/'native.err').open('xb') as stderr:
            result=subprocess.run(cmd,input=body.encode(),stdout=stdout,stderr=stderr)
        if result.returncode:raise ValueError((out/'native.err').read_text().strip())
        native=json.loads((out/'native.json').read_bytes())
        rows=list(explain(native,cells,tp,cap,allowed))
        inputs.update(receipt=digest(out/'native.json'),grid=digest(out/'grid.txt'))
    choices={}
    for key,(gpus,spend) in limits.items():
        good=[r for r in rows if r['gpus']<=gpus and r['result']=='within' and r['gpu_ns']<=spend]
        best=min((r['gpu_ns'] for r in good),default=None)
        ties=[r['name'] for r in good if r['gpu_ns']==best]
        choices[key]=dict(max_gpus=gpus,max_gpu_ns=spend,feasible=len(good),best_gpu_ns=best,
                          cost=str(price*best/HOUR) if good else None,ties=ties,
                          status='infeasible' if not good else ('tie' if len(ties)>1 else 'optimal'),
                          chosen=ties[0] if len(ties)==1 else None)
    answer=dict(schema='ServeFold.static-budget/1',scope='independent_p90_and_static_lease',
                objective='min_gpu_ns',price=str(price),tp=tp,inputs=inputs,excluded_by_cards=excluded,
                rows=rows,choices=choices)
    with (out/'result.json').open('x') as f:json.dump(answer,f,indent=2)
    return answer

def cli(argv):
    parser=ArgumentParser(description=__doc__)
    parser.add_argument('--config',required=True)
    parser.add_argument('--out',required=True)
    ns=parser.parse_args(argv)
    print(json.dumps(run(ns.config,ns.out)['choices'],indent=2))
    return 0

if __name__=='__main__':sys.exit(cli(sys.argv[1:]))
