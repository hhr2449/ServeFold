"""One native process per candidate versus one reused process, with identical outputs."""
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

ORDERS = ('AA','AB','BA','BA','AB','AA','AA','AA')
FIELDS = 'pages batch chunk budget n done delivered admissions computed preempt steps hit initial_hits redo_tokens'.split()
MAP = {**{k:k for k in FIELDS}, 'p90_ttft':'p90_ttft_ns','p90_e2e':'p90_e2e_ns','virtual_ns':'finish_ns'}


def one(base, window, output, method):
    ref = base/window/'reference/surface.csv'
    with ref.open() as f:
        expected = list(csv.DictReader(f))
    cmd = ['./bin/servefold',str(base/window/'requests.kvt'),'stream',expected[0]['pages'],'1','82',
           '64','2048','1','0','0','--reg=depth','--join=protect','--width=16384','--guard=gap']
    size = 1 if method=='A' else len(expected)
    lines = [f"{r['pages']} {r['batch']} {r['chunk']} -\n" for r in expected]
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    t0 = time.perf_counter()
    with output.open('xb') as dest:
        for start in range(0,len(lines),size):
            subprocess.run(cmd,input=''.join(lines[start:start+size]).encode(),stdout=dest,check=True)
    wall = time.perf_counter()-t0
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    rows = [json.loads(s) for s in output.read_text().splitlines()]
    for i,(r,ref) in enumerate(zip(rows,expected,strict=True)):
        for k,v in MAP.items():
            assert r[k]==int(ref[v]),(window,method,i,k,r[k],ref[v])
    return dict(window=window, method=method, processes=len(lines)//size, cells=len(rows),
                wall=wall,cpu=after.ru_utime+after.ru_stime-before.ru_utime-before.ru_stime,
                kernel=sum(r['run_s'] for r in rows),peak_child_kib=max(r['rss_kb'] for r in rows))


def main(base,out):
    out.mkdir()
    files = [Path(__file__),Path('bin/servefold'),*(base/w/'requests.kvt' for w in ('fine','held'))]
    spec = dict(orders=ORDERS,affinity=sorted(os.sched_getaffinity(0)),mode=82,workers=1,
                A='one process per cell',B='one process per surface',
                files={str(f):hashlib.sha256(f.read_bytes()).hexdigest() for f in files})
    (out/'plan.json').write_text(json.dumps(spec,indent=2))
    samples,summary=[],[]
    for name in ('fine','held'):
        pairs=[]
        for i,order in enumerate(ORDERS):
            pair=[]
            for j,m in enumerate(order):
                file = out/f'{name}-{i}-{j}.jsonl'
                r = one(base,name,file,m)
                samples.append(dict(pair=i,order=j,file=file.name,**r))
                pair.append(r)
            pairs.append(pair[::-1] if order=='BA' else pair)
        for metric in ('wall','cpu','kernel'):
            times=[(a[metric]*1000,b[metric]*1000) for a,b in pairs]
            summary.append(dict(window=name,metric=metric,**direction(times[1:5],[times[0],*times[5:]])))
    write(out/'pairs.csv',samples)
    write(out/'summary_ms.csv',summary)


if __name__=='__main__':
    main(*map(Path, sys.argv[1:]))
