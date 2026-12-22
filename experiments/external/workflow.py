"""Compare the unmodified BLIS scheduler + client with native ServeFold kernels."""
import csv
import json
from pathlib import Path
import sys
from time import perf_counter_ns

from measure import digest, freeze, launch, pairs, save, stats


CONFIG = {
    'low': ([128], [1], [32], 4),
    'wake': ([2], [1], [32], 2),
    'victim': ([2], [1], [32], 1),
    'pol64': ([1024], [1], [2048], 16),
    'polaris0001_0': ([32768,65536], [1], [2048], 64),
    'polaris1000_0': ([32768,65536], [1], [2048], 64),
    'private1': ([65536,131072], [1], [2048], 32),
    'private185': ([65536,131072], [1], [2048], 32),
    'weka_holdout': ([16384,32768,65536], [8,16], [4096,8192], 64)
}
LIMITS_NS = {'weka_holdout': (2_500_000_000, 367200_000_000_000, 28800_000_000_000, 32400_000_000_000),
             'polaris': (1200_000_000_000, 1800_000_000_000),
             'private': (2000_000_000_000, 3000_000_000_000)}


def p90(values):
    return sorted(values)[(len(values)*9-1)//10]


def score(case, lanes, src, tree_ids):
    with src.open() as f:
        header, *records = csv.reader(f)
    assert header == 'id,send,admit,first,finish,hit,preempt,computed'.split(',')
    assert len(tree_ids)==len(records)
    ttft, finished = [], {}
    for i, line in enumerate(records):
        rid, t0, t1, t2, t3, hit, pre, calc = map(int, line)
        assert i==rid and 0<=t0<=t1<=t2<=t3 and min(hit,pre,calc)>=0
        ttft.append(t2-t0)
        tree = tree_ids[i]
        finished[tree] = max(finished.get(tree,0), t3)
    result = dict(n=len(ttft), ttft=p90(ttft), finish=max(finished.values()))
    if case=='weka_holdout':
        assert sorted(finished)==list(range(36)) and len(ttft)==2868
        ordered = sorted(finished.values())
        result['delivery'] = p90(ordered)
        result['execution'] = p90([end-(ordered[i-lanes] if i>=lanes else 0) for i,end in finished.items()])
        t, f, r, d = LIMITS_NS[case]
        result['pass'] = (result['ttft']<=t and result['finish']<=f and result['execution']<=r and result['delivery']<=d)
    elif case.startswith(('polaris','private')):
        key = 'polaris' if case.startswith('polaris') else 'private'
        assert len(ttft)==(4096 if key=='polaris' else 512)
        t, f = LIMITS_NS[key]
        result['pass'] = result['ttft']<=t and result['finish']<=f
    else:
        result['pass'] = True
    return result


def engine(method):
    if method.startswith('blis-'):
        return './'+method
    return 'sf/bin/servefold-H' if method.endswith('H') else 'sf/bin/servefold'


def run(method, case, dest):
    start = perf_counter_ns()
    exe = engine(method)
    blis = method.startswith('blis-')
    mode = '1' if method.startswith('R') else ('82' if case.startswith('private') else 'auto')
    caps, lanes, budgets, batch = CONFIG[case]
    pages_arg, lanes_arg = (','.join(map(str,l)) for l in [caps,lanes])
    trace = Path('inputs')/(case+'.txt')
    with trace.open('rb') as f:
        tree_ids = [int(row.split(b' ', 1)[0]) for row in f]
    if not blis:
        packed = dest/'trace.kvt'
        launch(dest, [exe,'--pack',trace,packed,1], 'pack')
    cells, feasible = [], []
    for b in budgets:
        prefix = dest/f'q{b}'
        cmd = ([exe, trace, pages_arg, batch, b, 1, lanes_arg, prefix] if blis else
               [exe, packed, prefix, pages_arg, lanes_arg, mode, batch, b, 1, 0])
        if not blis and mode=='82':
            cmd.extend(['--guard=gap','--join=protect','--width=16384','--reg=depth'])
        launch(dest, cmd, f'q{b}')
        details = (dest / f'q{b}.stdout').read_text().splitlines()
        assert len(details)==len(lanes)*len(caps)
        for lane in lanes:
            for cap in caps:
                row = json.loads(details.pop(0))
                assert (lane,cap)==(row['lanes'],row['pages'])
                ext = 'go' if blis else str(row['mode'])
                suffix = f'.{lane}' if blis or len(lanes)>1 else ''
                path = Path(f'{prefix}{suffix}.{cap}.{ext}.csv')
                v = score(case,lane,path,tree_ids)
                row_record = {k:row[k] for k in ('steps','admissions','computed','hit','preempt','virtual_ns')}
                cells.append(dict(pages=cap,lanes=lane,budget=b,**v,**row_record))
                if v['pass']:
                    feasible.append((cap,lane,b))
    result = dict(cells=cells, best=min(feasible, default=None))
    save(dest/'selection.json', result)
    print(json.dumps(dict(best=result['best'], workflow_ns=perf_counter_ns()-start)))


def collect(dest):
    selection = json.loads((dest/'selection.json').read_text())
    req = sorted(dest.glob("q*.csv"))
    assert len(req)==len(selection['cells'])
    def label(p):
        fields = p.name.rsplit('.',2)[0].split('.')
        if len(fields)==2:
            fields.insert(1,'1')
        return '.'.join(fields)
    return dict(**selection, csv=[dict(label=label(p), sha256=digest(p)) for p in req])


def params(case):
    return dict(case=case, pages_lanes_budgets_batch=CONFIG[case], limits_ns=LIMITS_NS,
                tie_order="pages,lanes,budget", policy="fcfs", chunk=0, apc=1, reservation=0,
                csv="id,send,admit,first,finish,hit,preempt,computed", page_tokens=16, clock="position")


def cmd(m,c):
    return ["python3", "-B", "code/workflow.py", "run",m,c,"{dest}"]


def compare(out, case, methods):
    dirs = [out / m for m in methods]
    data = [collect(dest) for dest in dirs]
    report = {m:v for m,v in zip(methods,data)}
    report["exact"] = all(v==data[0] for v in data)
    save(out/'comparison.json',report)
    print(case, report['exact'], [v['best'] for v in data])


def single(out, case, methods):
    freeze(out, ['code/workflow.py','code/measure.py', f'inputs/{case}.txt', *map(engine,methods)],
           dict(methods=methods, **params(case)))
    for method in methods:
        dest = out/method
        dest.mkdir()
        print(case, method, flush=True)
        launch(dest,[*cmd(method,case)[:-1],dest])
    compare(out,case,methods)


def paired(out, case, method):
    methods = ('blis-batch',method)
    rows = pairs(out, {k:cmd(m,case) for k,m in zip('AB',methods)},
                 ['code/workflow.py','code/measure.py', f'inputs/{case}.txt', *map(engine,methods)],params(case))
    ref = collect(out/rows[0]['dest'])
    exact = all(collect(out/r['dest'])==ref for r in rows)
    save(out/'comparison.json',dict(exact=exact,reference=ref))
    if exact:
        save(out/'stats.json',[stats(rows,k) for k in ['wall_ns','cpu_ns']])
    print(case, exact)


if __name__ == '__main__':
    action, case_or_method, param, *rest = sys.argv[1:]
    if action=='run':
        run(case_or_method,param,Path(rest[0]))
    elif action=='paired':
        paired(Path(param),case_or_method,rest[0])
    elif action=='single':
        single(Path(param),case_or_method,rest)
    else:
        compare(Path(param),case_or_method,rest)
