"""Verify cold decisions and pair no rejection, issued tokens and elapsed deadlines."""
import csv
import hashlib
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import time
from analyze import direction, write

ROOT=Path('decision_raw')
FLAGS={'full':['--no-early'],'issued':['--issued-only'],'deadline':[]}
ORDERS=['AA','AB','BA','BA','AB','AA','AA','AA']


def evaluate(trace, rule, dest, truth):
    args=['./servefold','ask',trace+'.kvt','--grid','grid.json','--subset','primary',
          '--ttft-ms','1134.695618','--drain-s','8.519182614','--workers','4',
          '--out',str(dest),*FLAGS[rule]]
    t=time.perf_counter()
    u=resource.getrusage(resource.RUSAGE_CHILDREN)
    p=subprocess.run(args, stdout=subprocess.PIPE, check=True)
    wall=time.perf_counter()-t
    v=resource.getrusage(resource.RUSAGE_CHILDREN)
    r=json.loads(p.stdout)
    best=(r['best'] or {}).get('ordinal',-1)
    expected=min((i for i,ok in truth.items() if ok),default=-1)
    assert best==expected and r['decision']==('optimal' if best>=0 else 'infeasible')
    rows=[json.loads(line) for line in (dest/'metrics.jsonl').read_text().splitlines()]
    for m in rows:
        passed=m['status']=='complete' and m['p90_ttft_ns']<=1134695618 and m['drain_ns']<=8519182614
        assert passed==truth[m['ordinal']],(m,truth[m['ordinal']])
    return dict(window=trace,rule=rule,answer=best,executed=len(rows),early=r['states'].get('early_reject',0),
                overdue=sum(m.get('reason')=='overdue' for m in rows),
                physical=sum(m['iterations'] for m in rows),launches=r['launches'],wall=wall,
                cpu=v.ru_utime+v.ru_stime-u.ru_utime-u.ru_stime,kernel=r['kernel_s'],kernel_cpu=r['kernel_cpu_s'],
                peak=r['peak_rss_kib'])


def main(app):
    ROOT.mkdir()
    spec=dict(orders=ORDERS,groups=[('full','deadline'),('issued','deadline')],flags=FLAGS,
              sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              affinity=sorted(os.sched_getaffinity(0)),thresholds=[1134695618,8519182614])
    (ROOT/'plan.json').write_text(json.dumps(spec,indent=2))
    all_rows,summary=[],[]
    for trace,subset in [('development','primary'),('transfer','posthoc')]:
        with (app/subset/'surface.csv').open() as f:
            truth={int(r['ordinal']):int(r['p90_ttft_ns'])<=1134695618 and int(r['drain_ns'])<=8519182614 for r in csv.DictReader(f)}
        assert len(truth)==1280
        for left,right in spec['groups']:
            samples=[]
            for i,order in enumerate(ORDERS):
                values=[]
                for j,letter in enumerate(order):
                    dest=ROOT/f'{trace}-{left}-{i}-{j}'
                    x=evaluate(trace,left if letter=='A' else right,dest,truth)
                    print(dest,x['answer'],x['early'],x['overdue'],x['wall'],flush=True)
                    values.append(x)
                    all_rows.append(dict(left=left,pair=i,order=j,**x))
                samples.append(values)
                write(ROOT/'measured.csv',all_rows)
            for key in ('wall','cpu','kernel','kernel_cpu'):
                def sample(i):
                    x,y=samples[i]
                    if i in (2,3):
                        x,y=y,x
                    return x[key]*1000,y[key]*1000
                d=direction([sample(i) for i in (1,2,3,4)], [sample(i) for i in (0,5,6,7)])
                summary.append(dict(window=trace,left=left,right=right,metric=key,**d))
            write(ROOT/'summary_ms.csv',summary)


if __name__=='__main__':
    main(Path(sys.argv[1]))
