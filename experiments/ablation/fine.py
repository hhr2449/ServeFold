"""Rebuild two FineServe surfaces and check complete per-request outputs."""
import csv
import hashlib
import json
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root/'python'))
from search import pick
from workload import pack_csv, inspect


def call(*args):
    return json.loads(subprocess.check_output([root/'servefold', *map(str,args)]))


def rows(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def compare(a, b):
    left, right = rows(a/'surface.csv'), rows(b/'surface.csv')
    for x,y in zip(left,right,strict=True):
        i = x['ordinal']
        for k in ('ordinal pages batch chunk budget policy n done admissions delivered generated '
                  'computed hit initial_hits redo_tokens preempt steps p90_ttft_ns p90_e2e_ns finish_ns drain_ns').split():
            assert x[k] == y[k], (i,k,x[k],y[k])
        r = f'requests_{i}.csv'
        if (a/r).read_bytes() != (b/r).read_bytes():
            for j,(u,v) in enumerate(zip(rows(a/r), rows(b/r), strict=True)):
                assert u == v, (i,j,u,v)
    print('eight-column match',a,b,len(left),left[0]['n'])


def main():
    inputs, archive, out = map(Path, sys.argv[1:])
    out.mkdir(parents=True)
    queries = [list(map(int,line.split())) for line in (inputs/'queries.txt').read_text().splitlines()]
    queries += [[127397791,47969340196281],[127397792,47969340196281],[300000000,47969445000000]]
    (out/'queries.json').write_text(json.dumps(queries))
    for name in ('fine','held'):
        target=out/name
        target.mkdir()
        trace=target/'requests.kvt'
        src=inputs/(name+'.csv')
        extra=pack_csv(src,trace,1)
        data=inspect(trace)
        p=data['min_pages']
        print(name,hashlib.sha256(src.read_bytes()).hexdigest(),extra,data)
        grid=[dict(pages=m*p,batch=b,budget=2048,chunk=k,policy='fcfs')
              for m in (1,2,4) for k in (64,0) for b in (64,32)]
        spec=target/'grid.json'
        spec.write_text(json.dumps(grid,indent=2))
        for engine in ('auto','reference'):
            info=call('search',src,'--grid',spec,'--requests','--engine',engine,'--out',target/engine)
            print(engine,info['elapsed_s'],info['states'])
        a,b=target/'auto',target/'reference'
        compare(a,b)
        surface=a/'surface.csv'
        if name=='fine':
            for r,old in zip(rows(surface),rows(archive),strict=True):
                for k,v in old.items():
                    field={'p90_ttft':'p90_ttft_ns','virtual_ns':'finish_ns','p90_e2e':'p90_e2e_ns'}.get(k,k)
                    assert r[field]==v, (k,r[field],v)
            print('historical match',pick(surface,(150000000,'finish_ns',47970000000000)))
        decisions=[]
        for x,y in queries:
            d=pick(surface,(x,'finish_ns',y))
            assert d==pick(b/'surface.csv',(x,'finish_ns',y))
            decisions.append(d)
        (target/'truth.json').write_text(json.dumps(decisions,indent=2))
        print('expected ids', [d['best']['ordinal'] if d['best'] else None for d in decisions])


if __name__ == '__main__':
    main()
