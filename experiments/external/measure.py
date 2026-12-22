"""Pinned Linux process measurements, preserving individual outputs for exact checks."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
from statistics import median
from time import perf_counter_ns


def digest(path):
    h = sha256()
    with open(path, 'rb') as stream:
        for part in iter(lambda: stream.read(1048576), b''):
            h.update(part)
    return h.hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, indent=2)+"\n")


def utc():
    return datetime.now(timezone.utc).isoformat()


def freeze(out, files, params):
    out.mkdir(parents=True)
    cpu, = os.sched_getaffinity(0)
    save(out / 'freeze.json', dict(
        start=utc(), cpu=cpu, model=next(s.split(': ')[-1].strip() for s in Path('/proc/cpuinfo').read_text().splitlines()
                                           if s.startswith('model name')),
        kernel=platform.release(), python=platform.python_version(), warm_files=True,
        threads={k:os.getenv(k) for k in ('GOMAXPROCS','OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','RAYON_NUM_THREADS')},
        files={str(p):digest(p) for p in files}, params=params))


def launch(dest, argv, label="process"):
    argv = list(map(str, argv))
    started = utc()
    with (dest / (label+'.stdout')).open('wb') as stdout, (dest / (label+'.stderr')).open('wb') as stderr:
        actions = [(os.POSIX_SPAWN_DUP2, stdout.fileno(), 1), (os.POSIX_SPAWN_DUP2, stderr.fileno(), 2)]
        t0 = perf_counter_ns()
        pid = os.posix_spawnp(argv[0], argv, os.environ, file_actions=actions)
        _, status, use = os.wait4(pid, 0)
        dt = perf_counter_ns()-t0
    result = dict(start=started, finish=utc(), argv=argv, exit=os.waitstatus_to_exitcode(status),
                  wall_ns=dt, cpu_ns=round((use.ru_utime+use.ru_stime)*1e9),
                  user_s=use.ru_utime, system_s=use.ru_stime, maxrss_kib=use.ru_maxrss)
    save(dest / (label+'.json'), result)
    if status:
        raise RuntimeError(dest, label, result['exit'])
    return result


ORDER = ('AA','AB','BA','BA','AB','AA')


def pairs(out, commands, files, params):
    freeze(out, files, dict(order=ORDER, commands=commands, **params))
    raw = []
    for i, order in enumerate(ORDER):
        for j, method in enumerate(order):
            dest = out / f'{i}{j}{method}'
            dest.mkdir()
            print(utc(), dest, flush=True)
            r = launch(dest, [v.replace('{dest}',str(dest)) for v in commands[method]])
            raw.append(dict(order=order, method=method, dest=dest.name, **r))
            with (out/'raw.jsonl').open('a') as f:
                print(json.dumps(raw[-1]),file=f)
    return raw


def stats(rows, field):
    detail = []
    for i, order in enumerate(ORDER):
        a, b = rows[i*2:i*2+2]
        assert a['method']+b['method']==order
        if order=='BA':
            a,b = b,a
        u,v = a[field], b[field]
        detail.append(dict(order=order, a=a['dest'], b=b['dest'], first_value=u, second_value=v, delta=u-v, ratio=u/v))
    comp = [r for r in detail if r['order']!='AA']
    noise = median(abs(r['delta']) for r in detail if r['order']=='AA')
    by_order = {s:median(r['delta'] for r in comp if r['order']==s) for s in ('AB','BA')}
    delta = median(r['delta'] for r in comp)
    wins = {s:sum(r['delta']>0 for r in comp if r['order']==s) for s in by_order}
    direction = 1 if delta>0 else -1
    stable = (sum(direction*r['delta']>0 for r in comp)>=3
              and min(direction*x for x in by_order.values())>0 and abs(delta)>noise)
    return dict(field=field, pairs=detail, noise=noise, delta=delta, ratio=median(r['ratio'] for r in comp),
                wins_B=wins, order_delta=by_order, stable=stable,
                a_median=median(r['first_value'] for r in comp), b_median=median(r['second_value'] for r in comp))
