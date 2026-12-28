"""Private GPU/CPU KV, independent host quotas and selected shared DMA links."""
import json
import subprocess
from pathlib import Path

from engine import CORE
from workload import digest, pack_csv


def arguments(sub):
    p = sub.add_parser('tier', help='simulate private CPU offload and GPU reentry')
    p.add_argument('trace', type=Path, help='CSV or trusted external KVT1, identities ignored')
    p.add_argument('--config', type=Path, required=True, help='tier JSON, see docs/tier.md')
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--engine', choices=('page', 'span'), default='span')
    p.add_argument('--step', action='store_true', help='disable pure decode jumps and retry suppression')
    p.add_argument('--requests', action='store_true')
    p.add_argument('--events', action='store_true', help='record transfers and grants, implies --step')


def configure(config, path):
    def fields(x, names, optional=()):
        if not isinstance(x, dict) or (x.keys() - set(optional)) != set(names):
            raise ValueError('expected tier fields ' + ', '.join(names))

    def integers(*args):
        if not all(type(x) is int for x in args):
            raise ValueError('expected tier integer values')
        return args

    fields(config, ['page_kib', 'route', 'instances', 'links'])
    instances, links = config['instances'], config['links']
    if not all(isinstance(group, list) and group for group in (instances, links)):
        raise ValueError('expected nonempty tier arrays for instances and links')
    with path.open('w') as out:
        route = ('least', 'rr', 'work').index(config['route'])
        print(len(instances), len(links), route, *integers(config['page_kib']), file=out)
        keys = ['pages', 'host_pages', 'batch', 'budget', 'chunk']
        for row in instances:
            fields(row, keys + ['admission', 'link', 'offload'])
            admission = ('grant', 'known').index(row['admission'])
            policy = ('async', 'sync', 'prefix').index(row['offload'])
            print(*integers(*(row[k] for k in keys), admission, row['link']), policy, file=out)
        for row in links:
            fields(row, ['setup_ns', 'rates'], ['repeat_ns'])
            rates = row['rates']
            if not isinstance(rates, list) or not rates:
                raise ValueError('expected nonempty tier rates')
            print(*integers(row['setup_ns'], len(rates), row.get('repeat_ns',0)), file=out)
            for pair in rates:
                if not isinstance(pair, list) or len(pair) != 2:
                    raise ValueError('expected [time_ns, GiB/s] pairs for tier rates')
                print(*integers(*pair), file=out)


def run(a):
    config = json.loads(a.config.read_text(encoding='utf-8-sig'))
    a.out.mkdir(parents=True)
    configure(config, a.out/'system.txt')
    trace = a.trace.resolve()
    conversion = {}
    if trace.suffix != '.kvt':
        trace = a.out/'input.kvt'
        conversion = pack_csv(a.trace, trace, False)
    jump = not (a.step or a.events)
    cmd = [str(CORE.with_name('servefold-tier')), str(trace.resolve()), 'system.txt',
           a.engine, str(int(jump)), 'requests.csv' if a.requests else '-',
           'events.txt' if a.events else '-']
    with (a.out/('rounds.txt' if a.events else 'summary.json')).open('wb') as out:
        proc = subprocess.run(cmd, cwd=a.out, stdout=out, stderr=subprocess.PIPE)
    if proc.returncode:
        raise ValueError(proc.stderr.decode().strip())
    if a.events:
        (a.out/'summary.json').write_bytes(proc.stderr)
    stats = json.loads((a.out/'summary.json').read_bytes())
    result = dict(trace=digest(a.trace), conversion=conversion, config=config, engine=a.engine,
                  jump=jump, native=stats, command=cmd)
    (a.out/'run.json').write_text(json.dumps(result, indent=2)+'\n')
    return result
