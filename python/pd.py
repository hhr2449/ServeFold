"""External FCFS prefill/decode pools with serial or bandwidth-sharing DMA."""
import csv
import json
import os
import subprocess
from pathlib import Path

from engine import CORE
from workload import digest, integer_ns


def arguments(sub):
    p = sub.add_parser('pd', help='simulate disaggregated prefill/decode pools')
    p.add_argument('trace', type=Path, help='CSV or trusted external KVT1')
    p.add_argument('--config', type=Path, required=True, help='PD JSON, see docs/pd.md')
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--engine', choices=('page', 'step', 'span', 'heap'))
    p.add_argument('--fees', type=Path, help='AISim SF18_FPM1 manifest or exact table')
    p.add_argument('--fees-mode', choices=('native', 'memo', 'offline'))
    p.add_argument('--transfer', choices=('page', 'bisect', 'bound', 'phase'),
                   help='parallel link tracker for step, span or heap (default phase)')
    p.add_argument('--requests', action='store_true')
    p.add_argument('--events', action='store_true')
    p.add_argument('--routes', type=Path, help='for fixed routing, CSV with id,p,d columns')


def configure(config, path, fees=False):
    keys = {'prefill', 'decode', 'setup_ns', 'page_ns', 'route', 'reuse', 'release'}
    if not isinstance(config, dict) or set(config)-{'channels'} != keys:
        raise ValueError('expected PD fields ' + ', '.join(sorted(keys)))
    p, d = config['prefill'], config['decode']
    if not all(isinstance(group, list) and group for group in (p, d)):
        raise ValueError('expected nonempty prefill and decode arrays')
    if (config['route'] not in ('rr', 'least', 'cache', 'fixed') or type(config['reuse']) is not bool
            or config['release'] not in ('page', 'command')
            or type(config.get('channels', 1)) is not int
            or not all(type(config[k]) is int for k in ('setup_ns', 'page_ns'))):
        raise ValueError('invalid PD link or routing policy')
    with path.open('w') as out:
        print(len(p), len(d), config['setup_ns'], config['page_ns'],
              int(config['release'] == 'command'), int(config['reuse']), config['route'], file=out)
        base = ['pages', 'batch', 'launch_ns', 'token_ns']
        for workers, names in ((p, base + ['budget', 'chunk']), (d, base)):
            for x in workers:
                if fees and isinstance(x, dict):
                    if 'launch_ns' in x or 'token_ns' in x:
                        raise ValueError('omit synthetic launch_ns and token_ns for --fees')
                    x = dict(x, launch_ns=0, token_ns=0)
                    if 'kv_mib_per_gpu' in x:
                        mib = x.pop('kv_mib_per_gpu')
                        if 'pages' in x or type(mib) is not int:
                            raise ValueError('specify pages or integer kv_mib_per_gpu')
                        # SF18_FPM1 Qwen3-32B TP2, 16 tokens * 64 layers * K,V *
                        # 4 local heads * 128 channels * 2 BF16 bytes = 2 MiB.
                        x['pages'] = mib // 2
                if (not isinstance(x, dict) or set(x) != set(names)
                        or not all(type(x[k]) is int for k in names)):
                    raise ValueError('expected PD worker integer fields ' + ', '.join(names))
                print(*(x[k] for k in names), file=out)
        print(config.get('channels', 1), file=out)


def routes(source, target):
    with source.open(encoding='utf-8-sig', newline='') as f, target.open('w') as out:
        for r in csv.DictReader(f):
            print(int(r['id']), int(r['p']), int(r['d']), file=out)


def serialize(source, target):
    """Use the existing text path interner for CSV full-page labels."""
    prev = -1
    with source.open(encoding='utf-8-sig', newline='') as f, target.open('w') as out:
        records = csv.DictReader(f)
        fields = set(records.fieldnames or [])
        if not {'input_length', 'output_length'} <= fields or not {'arrival_ns', 'timestamp'} & fields:
            raise ValueError('expected input_length, output_length and arrival_ns or timestamp (ms)')
        for r in records:
            p, d = int(r['input_length']), int(r['output_length'])
            if r.get('stop_after'):
                d = min(d, int(r['stop_after']))
            at = int(r['arrival_ns']) if 'arrival_ns' in fields else integer_ns(r['timestamp'], 6)
            keys = list(map(int, r.get('prefix', '').split()))
            if not (0 <= at < 2**63 and prev <= at and min(p, d) >= 1 and p+d <= 524288
                    and 16*len(keys) <= p and all(0 <= k < 2**32 for k in keys)):
                raise ValueError(f'invalid PD arrival, length or prefix on line {records.line_num}')
            print(-1, at, p, d, 0, len(keys), *keys, file=out)
            prev = at


def run(a):
    config = json.loads(a.config.read_text(encoding='utf-8-sig'))
    if a.fees_mode and not a.fees:
        raise ValueError('--fees-mode requires --fees')
    mode = a.fees_mode or 'memo'
    engine = a.engine or ('step' if a.fees else 'span')
    if a.fees and (engine == 'heap' or (engine == 'span' and mode != 'offline')):
        raise ValueError('--fees requires page, step or offline span')
    a.out.mkdir(parents=True)
    configure(config, a.out/'system.txt', bool(a.fees))
    if (a.routes is not None) != (config['route'] == 'fixed'):
        raise ValueError('fixed routing and --routes must be specified together')
    if a.routes:
        routes(a.routes, a.out/'system.txt.routes')
    trace = a.trace.resolve()
    if trace.suffix != '.kvt':
        trace = a.out/'input.txt'
        serialize(a.trace, trace)
    cmd = [str(CORE.with_name('servefold-pd')), str(trace.resolve()), 'system.txt', engine,
           'requests.csv' if a.requests else '-', 'events.txt' if a.events else '-']
    env = None
    if a.transfer or a.fees:
        cmd.append(a.transfer or '')
    if a.fees:
        cmd.append('@'+mode+':'+str(a.fees.resolve()))
        env = dict(os.environ, SERVEFOLD_FEES18=str(Path(__file__).with_name('fees18.py').resolve()))
        for name in ('SERVEFOLD_FEES18_EXPORT', 'SERVEFOLD_FEES18_TRACE'):
            if name in env:
                env[name] = str(Path(env[name]).resolve())
    proc = subprocess.run(cmd, cwd=a.out, capture_output=True, text=True, env=env)
    if proc.returncode:
        raise ValueError(proc.stderr.strip())
    stats = json.loads(proc.stdout)
    result = dict(trace=digest(a.trace), config=config, engine=engine, native=stats, command=cmd)
    if a.fees:
        result['fees_sha256'] = digest(a.fees)
    if a.routes:
        result['routes'] = digest(a.routes)
    (a.out/'summary.json').write_text(json.dumps(stats, indent=2)+'\n')
    (a.out/'run.json').write_text(json.dumps(result, indent=2)+'\n')
    return result
