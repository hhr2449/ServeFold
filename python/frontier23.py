"""Read an existing sweep23 study and find every change to the minimum GPU count."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import re


def _checked(path,expected):
    data=path.read_bytes()
    if hashlib.sha256(data).hexdigest()!=expected:
        raise ValueError(f'evidence changed: {path.name}')
    return data


def _candidate(root,cell,n,rate):
    name=cell['config']
    data=_checked(root/name.split('-')[0]/(name+'.csv'),cell['rows_sha256'])
    waits=[]
    drain=0
    for i,r in enumerate(csv.DictReader(io.StringIO(data.decode()))):
        send,first,end=map(int,(r['send'],r['first'],r['finish']))
        if int(r['id'])!=i or not send<=first<=end:
            raise ValueError(f'inconsistent row {i} in {name}')
        waits.append(first-send)
        drain=max(drain,end)
    if len(waits)!=n or drain!=cell['duration_ns'] or sum(waits)!=cell['sum_first_ns']:
        raise ValueError(f'inconsistent receipts in {name}')
    mean=(sum(waits)+n-1)//n
    need=(rate*drain+999999999)//1000000000
    kth=sorted(waits)[need-1] if 0<need<=n else None
    threshold=max(mean,kth or 0,1) if need<=n else None
    return dict(gpus=cell['gpus'],mean_ceiling_ns=mean,needed=need,kth_ns=kth,threshold_ns=threshold)


def bands(candidates,missing):
    """Report count only. At equal counts the application still needs a tie-break."""
    first={}
    for row in candidates.values():
        g,t=row['gpus'],row['threshold_ns']
        if t is not None:
            first[g]=min(t,first.get(g,t))
    result=[]
    for lo in sorted({1,*first.values()}):
        cost=min((g for g,t in first.items() if t<=lo),default=None)
        if missing and (cost is None or min(missing.values())<cost):
            status='unresolved'
        elif cost is None:
            status='infeasible'
        else:
            status='minimum_cards'
        if result and (result[-1]['status'],result[-1]['known_upper_gpus'])==(status,cost):
            continue
        if result:
            result[-1]['through_ns']=lo-1
        result.append(dict(from_ns=lo,through_ns=None,status=status,known_upper_gpus=cost,
                           minimum_gpus=cost if status=='minimum_cards' else None))
    return result


def run(root,*,rate=0,through=None):
    root=Path(root)
    raw=(root/'search.json').read_bytes()
    report=json.loads(raw)
    if report['schema']!='ServeFold.sweep23/1' or type(rate) is not int or rate<0:
        raise ValueError('expected a sweep23 study and a nonnegative integer rate')
    for key,filename in [('input','trace.csv'),('ids','ids.csv')]:
        _checked(root/'input'/filename,report['identity'][key])
    queries=report['queries']
    if through is not None and through not in queries:
        raise ValueError('unknown query cutoff')
    grid=None
    executed={}
    for key,q in queries.items():
        slots={}
        for c in q['ledger']:
            name=c['config']
            parts=re.fullmatch(r'r([1-4])-b[1-9][0-9]*-q[1-9][0-9]*',name)
            if not parts or name in slots or int(parts[1])*report['tp']!=c['gpus']:
                raise ValueError(f'inconsistent sweep cell {name}')
            slots[name]=c['gpus']
            if c['source']=='not_run':
                continue
            if c['source']=='execute' and name not in executed:
                executed[name]=c
            elif c['source']!='reuse' or name not in executed or c['rows_sha256']!=executed[name]['rows_sha256']:
                raise ValueError(f'bad reuse identity for {name}')
        if grid is None:
            grid=slots
        if not grid or grid!=slots:
            raise ValueError('candidate set changed across queries')
        if key==through:
            break
    cells={k:_candidate(root,c,report['requests'],rate) for k,c in executed.items()}
    missing={k:v for k,v in grid.items() if k not in cells}
    return dict(schema='ServeFold.frontier23/1',study_sha256=hashlib.sha256(raw).hexdigest(),
                clock=report['identity']['clock'],through=through,min_goodput_rps=rate,
                unknown=missing,cells=cells,intervals=bands(cells,missing))


def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('study',type=Path)
    p.add_argument('--through',help='only consume ledgers through this query, inclusive')
    p.add_argument('--min-goodput-rps',type=int,default=0)
    a=p.parse_args(argv)
    print(json.dumps(run(a.study,rate=a.min_goodput_rps,through=a.through),indent=2))


if __name__=='__main__':
    import sys
    cli(sys.argv[1:])
