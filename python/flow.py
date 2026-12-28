"""Conditional request releases and priority scheduling on the native pool."""
import csv
import json
import subprocess
from collections import defaultdict

from engine import binary, verify_reclaim
from workload import digest

SIG = ('done', 'ok', 'fail', 'on_time', 'late', 'tool_ok', 'tool_timeout')
ENGINES = {'reference': 1, 'physical': 2, 'exact': 112}


def arguments(sub):
    p = sub.add_parser('flow', help='simulate conditional requests and shared FIFO tools')
    from pathlib import Path
    p.add_argument('graph', type=Path)
    p.add_argument('--pages', type=int, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--batch', type=int, default=64)
    p.add_argument('--budget', type=int, default=2048)
    p.add_argument('--chunk', type=int, default=0)
    p.add_argument('--engine', choices=ENGINES, default='exact')
    p.add_argument('--reclaim', choices=('head','tail'), default='tail')
    p.add_argument('--page-size', type=int, choices=(8,16,32,64), default=16)
    p.add_argument('--admission', choices=('grant','known'), default='grant')
    p.add_argument('--clock', choices=('stages','position'), default='position')
    p.add_argument('--priority', action='store_true')
    p.add_argument('--decode-first', action='store_true')
    p.add_argument('--step', action='store_true')
    p.add_argument('--events', action='store_true')
    g = p.add_mutually_exclusive_group()
    g.add_argument('--fair-chunk', type=int)
    g.add_argument('--surge')


def serialize(tasks, a):
    if not tasks:
        raise ValueError('empty graph')
    extended = any('tool' in t for t in tasks)
    servers = {}
    with (a.out/'tasks.txt').open('w') as f, (a.out/'signals.txt').open('w') as g:
        if extended:
            print(17, end=' ', file=g)
        print(int(a.priority), file=g)
        for i, task in enumerate(tasks):
            p, d = task['input_length'], task['output_length']
            if 'stop_after' in task:
                d = min(d, task['stop_after'])
            at = task.get('release_ns', 0)
            keys = task.get('prefix', [])
            if not (0 <= at < 2**63 and min(p,d) > 0 and p+d <= 524288 and
                    len(keys)*a.page_size <= p and all(0 <= x < 2**32 for x in keys)):
                raise ValueError(f'invalid lengths, prefix or release at task {i}')
            print(0, at, p, d, 0, len(keys), *keys, file=f)
            deps = task.get('after', [])
            order = task.get('priority', 0)
            age = task.get('age_ns', 0)
            boost = task.get('boost', 0)
            due = task.get('slo_ns', 2**63-1)
            if not (0 <= age < 2**63 and 0 <= due < 2**63 and
                    0 <= min(order,boost) <= max(order,boost) < 2**31):
                raise ValueError(f'invalid priority, age or deadline at task {i}')
            if task.get('join','all') not in ('all','any'):
                raise ValueError('join must be all or any')
            print(order, age, boost, due, int(task.get('failed',False)),
                  int(task.get('join')=='any'), len(deps), file=g)
            if 'tool' in task:
                tool = task['tool']
                if not isinstance(tool, dict) or set(tool) - {'name','duration_ns','timeout_ns'}:
                    raise ValueError(f'invalid tool at task {i}')
                name = tool['name']
                d, h = tool['duration_ns'], tool.get('timeout_ns', -1)
                if not (isinstance(name, str) and name.strip() and type(d) is int and 0 < d < 2**63
                        and ('timeout_ns' not in tool or type(h) is int and 0 <= h < 2**63)):
                    raise ValueError(f'invalid tool name, duration or timeout at task {i}')
                print(servers.setdefault(name,len(servers)), d, h, file=g)
            elif extended:
                print(-1, file=g)
            for edge in deps:
                prev, delay = edge['id'], edge.get('delay_ns',0)
                if not (0 <= prev < i and 0 <= delay < 2**63):
                    raise ValueError(f'need topological order and nonnegative delay at {i}')
                when = edge.get('when','done')
                if when not in SIG or (when.startswith('tool_') and 'tool' not in tasks[prev]):
                    raise ValueError(f'invalid signal {when!r} from task {prev} at task {i}')
                print(prev, SIG.index(when), delay, file=g)
    return extended


def run(a):
    tasks = json.loads(a.graph.read_text(encoding='utf-8-sig'))
    a.out.mkdir(parents=True)
    extended = serialize(tasks,a)
    mode = ENGINES[a.engine]
    cmd = [binary(a), 'tasks.txt', 'run', a.pages, 1, mode, a.batch, a.budget, 1,
           int(a.admission=='known'), int(a.events)]
    if a.clock == 'stages':
        cmd += [2**63-1,2**63-1,'fixed']
    if mode == 112:
        cmd += ['--width=65536','--guard=gap']
    cmd += ['--flow16=signals.txt']
    if a.chunk:
        cmd += [f'--chunk={a.chunk}']
    if a.fair_chunk is not None:
        cmd += [f'--fair-chunk={a.fair_chunk}']
    if a.surge:
        cmd += ['--surge='+a.surge]
    for flag in ('step','decode_first'):
        if getattr(a,flag):
            cmd += ['--'+flag.replace('_','-')]
    with (a.out/('events.txt' if a.events else 'summary.json')).open('wb') as out:
        proc = subprocess.run(list(map(str,cmd)),cwd=a.out,stdout=out,stderr=subprocess.PIPE)
    if proc.returncode:
        raise ValueError(proc.stderr.decode().strip())
    if a.events:
        (a.out/'summary.json').write_bytes(proc.stderr)
    stats = json.loads((a.out/'summary.json').read_bytes())
    verify_reclaim(stats, a.reclaim)
    tenants = defaultdict(lambda:dict(completed=0,late=0,failed=0,work=0,ttft_sum_ns=0))
    raw = a.out/f'run.{a.pages}.{mode}.csv'
    extra = []
    if extended:
        extra = ['tool','tool_start_ns','tool_end_ns','tool_status']
        with raw.with_suffix('.tools.csv').open() as f:
            calls = {r['id']:r for r in csv.DictReader(f)}
    with raw.open() as f, (a.out/'tasks.csv').open('w',newline='') as g:
        rows = csv.DictReader(f)
        w = csv.DictWriter(g, fieldnames=[*rows.fieldnames,'tenant','status','late',*extra])
        w.writeheader()
        for task, r in zip(tasks, rows, strict=True):
            r['tenant'] = str(task.get('tenant','default'))
            t = int(r['send'])
            if t < 0:
                r['status'] = 'skipped'
            else:
                failed = task.get('failed',False)
                r['status'] = 'failed' if failed else 'ok'
                r['late'] = int(int(r['finish'])-t > task.get('slo_ns',2**63-1))
                x = tenants[r['tenant']]
                x['completed'] += 1
                x['late'] += r['late']
                x['failed'] += failed
                x['ttft_sum_ns'] += int(r['first'])-t
                x['work'] += int(r['computed'])
                if 'tool' in task and not failed:
                    r.update(calls[r['id']])
                    r['tool'] = task['tool']['name']
            w.writerow(r)
    result = dict(graph=digest(a.graph), engine=a.engine, tasks=len(tasks), tenants=tenants,
                  native=stats, command=list(map(str,cmd)))
    (a.out/'run.json').write_text(json.dumps(result,indent=2)+'\n')
    return result
