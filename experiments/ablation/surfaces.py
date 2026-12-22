"""Pair complete surface strategies. External metrics come from independent replays."""
from pathlib import Path
import csv
import hashlib
import json
import resource
import subprocess
import sys
import time
import os
from analyze import direction, write

OUT = Path('surface_raw')
ORDERS=['AA','AB','BA','BA','AB','AA','AA','AA']
CHECK='pages batch chunk budget policy n done delivered p90_ttft_ns p90_e2e_ns finish_ns drain_ns hit initial_hits preempt computed redo_tokens admissions generated steps'.split()
STRATEGIES={'full':['--no-batch-reuse','--no-capacity-reuse'],
            'width':['--no-capacity-reuse'],
            'local':['--tiles','--no-capacity-reuse'],
            'cross':['--tiles'],
            'policy':['--policy-reuse'],
            'joint':['--policy-reuse','--shared-width']}


def load(path):
    with path.open() as f:
        return {int(r['ordinal']):r for r in csv.DictReader(f)}


def execute(trace,grid,method,dest,truth,workers=1):
    args=['./servefold','search',trace+'.kvt','--grid',grid,'--workers',str(workers),'--out',dest]
    start=time.perf_counter()
    pre=resource.getrusage(resource.RUSAGE_CHILDREN)
    run=subprocess.run([*args,*STRATEGIES[method]],stdout=subprocess.PIPE,check=True)
    elapsed=time.perf_counter()-start
    post=resource.getrusage(resource.RUSAGE_CHILDREN)
    info=json.loads(run.stdout)
    rows=load(dest/'surface.csv')
    assert rows.keys()==truth.keys()
    for i,r in rows.items():
        for k in CHECK:
            assert r[k]==truth[i][k],(trace,method,i,k,r[k],truth[i][k])
    meta=[json.loads(s) for s in (dest/'metrics.jsonl').read_text().splitlines()]
    total=lambda k:sum(r.get(k,0) for r in meta)
    return dict(trace=trace,output=str(dest),method=method,workers=workers,n=len(rows),
        simulated=info['simulated_requests'],executed=info['executed'],launches=info['launches'],
        policy=sum(r['reason']=='policy' for r in rows.values()),width=sum(r['reason']=='width' for r in rows.values()),
        both=sum(r['reason']=='policy+width' for r in rows.values()),cross=total('capacity_requests'),
        reused=total('reused_requests'),rollbacks=total('rollbacks'),iterations=total('iterations'),
        wall=elapsed,cpu=post.ru_utime+post.ru_stime-pre.ru_utime-pre.ru_stime,
        driver=info['elapsed_s'],kernel=info['kernel_s'],kernel_cpu=info['kernel_cpu_s'],
        rss=info['peak_rss_kib'],native=info['native_peak_kib'])


def main():
    base, app=map(Path,sys.argv[1:])
    OUT.mkdir()
    spec=dict(orders=ORDERS,strategies=STRATEGIES,metrics=CHECK,
              affinity=sorted(os.sched_getaffinity(0)),script=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              binary=hashlib.sha256(Path('bin/servefold').read_bytes()).hexdigest(),
              qwen='all master cells for behavioral verification, primary k=24 for short pairs')
    (OUT/'plan.json').write_text(json.dumps(spec,indent=2))
    records,summary=[],[]
    for name in ('fine','held','development','transfer'):
        if name in ('fine','held'):
            grid=name+'.json'
            truth=load(base/name/'reference/surface.csv')
            groups=[('full','width'),('width','local'),('local','cross'),('full','cross')]
        else:
            primary,delta=('primary','delta') if name=='development' else ('posthoc','posthoc_delta')
            all_rows=load(app/primary/'surface.csv')|load(app/delta/'surface.csv')
            assert len(all_rows)==10240
            info=execute(name,'grid.json','joint',OUT/(name+'-extended'),all_rows)
            records.append(dict(label='extended',pair=-1,order=0,**info))
            print(records[-1],flush=True)
            truth={k:v for k,v in load(app/primary/'surface.csv').items() if v['pages']=='17408'}
            assert len(truth)==160
            grid=OUT/(name+'.json')
            grid.write_text(json.dumps([{k:r[k] if k=='policy' else int(r[k]) for k in
                ('ordinal','pages','batch','budget','chunk','policy')} for r in truth.values()]))
            groups=[('full','policy'),('policy','joint'),('full','joint')]
        for left,right in groups:
            label=left+'-'+right
            samples=[]
            for i,pair in enumerate(ORDERS):
                values=[]
                for j,letter in enumerate(pair):
                    dest=OUT/f'{name}-{label}-{i}-{j}'
                    rec=execute(name,grid,left if letter=='A' else right,dest,truth)
                    records.append(dict(label=label,pair=i,order=j,**rec))
                    values.append(rec)
                samples.append(values)
            for key in ('wall','cpu','driver','kernel','kernel_cpu'):
                def sample(i):
                    x,y=samples[i]
                    if i in (2,3):
                        x,y=y,x
                    return x[key]*1000,y[key]*1000
                d=direction([sample(i) for i in (1,2,3,4)], [sample(i) for i in (0,5,6,7)])
                summary.append(dict(case=name,label=label,metric=key,**d))
            write(OUT/'summary_ms.csv',summary)
            write(OUT/'measured.csv',records)
            print(name,label,summary[-5]['ratio'],summary[-5]['stable'],flush=True)


if __name__=='__main__':
    main()
