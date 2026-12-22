"""ServeFold E5. Cold CLI runs from KVT1, no cross-query result cache."""
import csv
import hashlib
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'python'))
from search import pick


def cpu():
    u = resource.getrusage(resource.RUSAGE_CHILDREN)
    return u.ru_utime + u.ru_stime


def fingerprint(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def plan(base, name):
    if name == 'fine':
        return json.loads((base/'queries.json').read_text())
    # Held spans >200,000 s. Original absolute limits all fail. Re-anchor
    # to the distinct nearest-rank and finish breakpoints of its own surface.
    with (base/name/'reference/surface.csv').open() as f:
        rows = list(csv.DictReader(f))
    limits = lambda key: sorted({int(r[key]) for r in rows})
    return [(x,y) for x in limits('p90_ttft_ns') for y in limits('finish_ns')]


def seconds(n, digits):
    return f'{n//10**digits}.{n%10**digits:0{digits}}'


def evaluate(folder, name, info, seq, order, b, c, m, i, xy, truth):
    flag = lambda on, switch: [] if on else [switch]
    dest = folder/f'{name}-{b}{c}-{seq}-{order}-{i}'
    args = [ROOT/'servefold','ask',info/'requests.kvt','--grid',info/'grid.json',
            '--ttft-ms',seconds(xy[0],6),'--finish-s',seconds(xy[1],9),
            '--out',dest,'--tiles','--workers','1',*flag(m,'--no-mixed'),
            *flag(b,'--no-bound'),*flag(c,'--no-capacity-reuse')]
    start, c0 = time.perf_counter(), cpu()
    p = subprocess.run(args, stdout=subprocess.PIPE, check=True)
    wall, cpu_s = time.perf_counter()-start, cpu()-c0
    r = json.loads(p.stdout)
    assert r['decision']==truth['decision'] and (r['best'] or {}).get('ordinal') == (truth['best'] or {}).get('ordinal'), (args,truth,r)
    metrics = [json.loads(s) for s in (dest/'metrics.jsonl').read_text().splitlines()]
    count = lambda k: sum(row.get(k,0) for row in metrics)
    actual = [row for row in metrics if row['executed']]
    return dict(window=name, pair=seq, order=order, bound=b, capacity=c, mixed=m, query=i,
                ttft=xy[0],finish=xy[1],answer=(r['best'] or {}).get('ordinal',-1),
                considered=len(metrics), filtered=r['states'].get('bound',0),
                logical=sum(row['status']!='bound' for row in metrics),
                fixed=sum(row['status']!='bound' and row['chunk']==64 for row in metrics),
                early=r['states'].get('early_reject',0),actual=len(actual),
                actual_fixed=sum(row['chunk']==64 for row in actual),
                simulated=count('simulated_requests'), reused=count('reused_requests'),
                cross=count('capacity_requests'), rollbacks=count('rollbacks'),
                physical=count('iterations'), fill=count('fill_rounds'), fill_visits=count('fill_visits'),
                wall_s=wall,cpu_s=cpu_s,driver_s=r['elapsed_s'],kernel_s=r['kernel_s'],
                kernel_cpu_s=r['kernel_cpu_s'],peak_kib=r['peak_rss_kib'])


def main():
    base, folder = map(Path,sys.argv[1:])
    folder.mkdir(parents=True)
    orders = ['AA','AB','BA','BA','AB','AA','AA','AA']
    spec = dict(orders=orders, A='mixed off', B='mixed on', clock='position', pure=True,
                width=True, early=True, affinity=sorted(os.sched_getaffinity(0)),
                binary=fingerprint(ROOT/'bin/servefold'), script=fingerprint(Path(__file__)),
                windows={k:plan(base,k) for k in ('fine','held')})
    (folder/'plan.json').write_text(json.dumps(spec,indent=2))
    with (folder/'raw.csv').open('w',buffering=1) as f:
        writer=None
        for name, queries in spec['windows'].items():
            info=base/name
            truths=[pick(info/'reference/surface.csv',(x,'finish_ns',y)) for x,y in queries]
            for b,c in [(0,0),(0,1),(1,0),(1,1)]:
                for seq, opts in enumerate(orders):
                    for order, letter in enumerate(opts):
                        start=time.perf_counter()
                        for i,(xy,truth) in enumerate(zip(queries,truths,strict=True)):
                            row=evaluate(folder,name,info,seq,order,b,c,int(letter=='B'),i,xy,truth)
                            if not writer:
                                writer=csv.DictWriter(f,fieldnames=list(row))
                                writer.writeheader()
                            writer.writerow(row)
                        print(name,b,c,seq,order,letter,round(time.perf_counter()-start,3),flush=True)


if __name__=='__main__':
    main()
