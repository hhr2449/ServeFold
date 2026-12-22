"""Canonical decision order, bounded streaming search and reusable evidence."""
import csv
import json
import os
import platform
import resource
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from engine import CORE, Stream, absolute, certificate, group, resolve
from workload import AXES, bounds, candidates, digest, inspect, pack_csv

VALID = ('complete', 'reused')
FIELDS = ('ordinal pages batch budget chunk policy status executed reason source proof_peak proof_free '
          'n done delivered p90_ttft_ns p90_e2e_ns first_send_ns last_send_ns last_finish_ns finish_ns drain_ns '
          'initial_hits hit preempt redo_tokens reprocessed computed admissions generated steps '
          'requested_engine resolved_engine dispatch_reason fallback_reason mode selected apc '
          'peak_live min_free failed iterations jump_steps fill_rounds run_s kernel_cpu_s rss_kb '
          'elapsed_s input_sha256 candidates').split()


def save(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True, default=str)+'\n')


def rank(r):
    return int(r['pages']), int(r['ordinal'])


def satisfies(r, limits):
    x, key, y = limits
    return (r['status'] in VALID and int(r['done']) == int(r['n'])
            and int(r['p90_ttft_ns']) <= x and int(r[key]) <= y)


def choose(rows, limits, expected):
    feasible = [r for r in rows if satisfies(r, limits)]
    best = min(feasible, key=rank, default=None)
    uncertain = [r for r in rows if r['status'] not in (*VALID, 'bound', 'early_reject')]
    unknown = len(rows) != expected or any(not best or rank(r) < rank(best) for r in uncertain)
    if best:
        best = {k:best[k] for k in (*AXES, 'ordinal','n','done','p90_ttft_ns','finish_ns','drain_ns','status')}
    return dict(decision='unknown' if unknown else 'optimal' if best else 'infeasible',
                best=best, feasible_seen=len(feasible), candidates=expected,
                limits_ns={'p90_ttft_ns': limits[0], limits[1]: limits[2]})


def pick(path, limits):
    with path.open(encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    if not rows or any(r['status'] not in VALID for r in rows):
        raise ValueError('pick requires full metrics, not a decision log')
    if len({(r['input_sha256'], r['candidates']) for r in rows}) != 1:
        raise ValueError('inconsistent surfaces')
    if len({int(r['ordinal']) for r in rows}) != len(rows):
        raise ValueError('duplicate ordinal')
    for r in rows:
        for k in (*AXES[:-1], 'ordinal', 'n', 'done', 'p90_ttft_ns', 'finish_ns', 'drain_ns'):
            r[k] = int(r[k])
    return choose(rows, limits, int(rows[0]['candidates']))


def cpu():
    u = resource.getrusage(resource.RUSAGE_CHILDREN)
    return time.process_time() + u.ru_utime + u.ru_stime


def rss(pid):
    try:
        with open(f'/proc/{pid}/statm') as f:
            return int(f.read().split()[1]) * os.sysconf('SC_PAGE_SIZE')//1024
    except (FileNotFoundError, ProcessLookupError):
        return 0


def fingerprint(a, data, cells, trace, limits):
    source = CORE.parents[1]
    files = [source/'servefold', *sorted((source/'python').glob('*.py'))]
    info = source/'bin'/'build.txt'
    return dict(protocol=1, version='0.1.0-rc1', trace=digest(a.trace), kvt=digest(trace), input=data,
                executable=digest(CORE), driver={p.name:digest(p) for p in files},
                build=info.read_text() if info.exists() else '', python=platform.python_version(),
                profile=digest(a.profile) if a.profile else 'synthetic-position-v11',
                metrics='ns/nearest-rank/first-send-or-last-send', candidates=cells,
                options={k:v for k,v in vars(a).items() if k not in
                         ('out','resume','grid','subset','trace','profile','ttft_ms','drain_s','finish_s','seconds')},
                limits=list(limits) if limits else None)


def reload_log(path, cells, requests):
    seen = {}
    expected = {c['ordinal']: c for c in cells}
    with path.open('rb+') as f:
        while line := f.readline():
            if not line.endswith(b'\n'):
                f.seek(-len(line), 1)
                f.truncate()
                break
            r = json.loads(line)
            i = r['ordinal']
            if i in seen or any(r[k] != v for k,v in expected[i].items()):
                raise ValueError(f'invalid checkpoint row {i}')
            if r['status'] not in (*VALID, 'early_reject', 'bound'):
                raise ValueError(f'unexpected checkpoint status for {i}')
            if requests and not (path.parent/f'requests_{i}.csv').is_file():
                raise ValueError(f'missing request dump {i}')
            seen[i] = r
    return seen


def grant(c):
    return min(c['budget'], c['chunk'] or c['budget'])


def execute(a, limits):
    start, cpu0 = time.perf_counter(), cpu()
    elapsed = lambda: time.perf_counter()-start
    original, grid = candidates(a)
    a.out.mkdir(parents=True, exist_ok=a.resume)
    trace = a.trace.resolve()
    extra = {}
    if trace.suffix == '.csv':
        trace = (a.out/'input.kvt').resolve()
        stage = trace.with_suffix('.tmp')
        extra = pack_csv(a.trace, stage, int(a.apc != 'off'))
        if a.resume and digest(stage) != digest(trace):
            raise ValueError('different input on resume')
        stage.replace(trace)
    elif trace.suffix != '.kvt':
        raise ValueError('use .csv or .kvt')
    data = dict(inspect(trace), **extra)
    if a.apc and data['apc'] != int(a.apc == 'on'):
        raise ValueError('APC contradicts the KVT1 header')
    cells = [resolve(a, data, c) for c in grid]
    manifest = fingerprint(a, data, cells, trace, limits)
    frozen = a.out/'manifest.json'
    journal = a.out/'metrics.jsonl'
    if a.resume:
        if json.loads(frozen.read_text()) != manifest:
            raise ValueError('resume needs the same input, executable, driver, cells and settings')
        seen = reload_log(journal, cells, a.requests)
    else:
        save(frozen, manifest)
        seen = {}
    prior = set(seen)
    ask = a.action == 'ask'
    static = {}
    if ask and not a.no_bound:
        grants = {grant(c) for c in cells if c['proof_domain']}
        if grants:
            static = bounds(trace, grants)
    prepared = elapsed()
    streams = [Stream(a, data, trace, limits) for _ in range(a.workers)]
    stats = dict(peak_rss_kib=rss('self'))
    sources = defaultdict(list)
    for r in seen.values():
        if r['proof_domain'] and r['status'] == 'complete':
            sources[group(r)].append(r)
    cutoff = min((rank(r) for r in seen.values() if ask and satisfies(r, limits)), default=None)
    todo = [c for c in cells if c['ordinal'] not in seen]
    if ask:
        todo.sort(key=rank)
    else:
        todo.sort(key=lambda c: (group(c), c['chunk'], c['pages'], -c['batch'], c['ordinal']))
    # Assign each stream one contiguous slice to amortize native startup.
    n = (len(todo)+a.workers-1)//a.workers
    partitions = [todo[j*n:(j+1)*n] for j in range(a.workers)]
    writing = 0.
    with journal.open('a', buffering=1) as log:
        def record(r):
            nonlocal cutoff, writing
            begin = elapsed()
            r.update(elapsed_s=begin, input_sha256=manifest['trace'], candidates=len(cells))
            log.write(json.dumps(r, separators=(',', ':'))+'\n')
            seen[r['ordinal']] = r
            if r['proof_domain'] and r['status'] == 'complete':
                sources[group(r)].append(r)
            if ask and satisfies(r, limits) and (cutoff is None or rank(r) < cutoff):
                cutoff = rank(r)
            writing += elapsed()-begin

        def plan(c):
            if static and c['proof_domain']:
                x,y = static[grant(c)]
                if x > limits[0] or y > absolute(data, limits):
                    return dict(c, status='bound', executed=False, reason='private_clock',
                                ttft_bound=x, absolute_end_bound=y)
            if not (a.no_batch_reuse and a.no_capacity_reuse):
                return certificate(c, sources[group(c)], a)

        try:
            with ThreadPoolExecutor(max_workers=a.workers) as pool:
                for i in range(n):
                    if a.seconds and elapsed() >= a.seconds:
                        break
                    pending = []
                    for j, stream in enumerate(streams):
                        if ask:
                            index = i*a.workers+j
                            if index >= len(todo) or (cutoff and rank(todo[index]) >= cutoff):
                                break
                            cell = todo[index]
                        else:
                            if i >= len(partitions[j]):
                                continue
                            cell = partitions[j][i]
                        r = plan(cell)
                        if r:
                            record(r)
                        elif a.workers == 1:
                            record(stream.run(cell))
                        else:
                            pending.append(pool.submit(stream.run, cell))
                    for future in as_completed(pending):
                        record(future.result())
                    peak = rss('self') + sum(rss(s.proc.pid) for s in streams if s.proc)
                    stats['peak_rss_kib'] = max(stats['peak_rss_kib'], peak)
                    if cutoff:
                        break
        finally:
            for s in streams:
                s.close()
    process_end = elapsed()
    rows = []
    for c in cells:
        if c['ordinal'] in seen:
            rows.append(seen[c['ordinal']])
        else:
            state = 'unneeded' if cutoff and rank(c) > cutoff else 'pending'
            rows.append(dict(c, status=state, executed=False, candidates=len(cells),
                             input_sha256=manifest['trace']))
    with (a.out/('decision.csv' if ask else 'surface.csv')).open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)
    fresh = [r for i,r in seen.items() if i not in prior and r['executed']]
    stats.update(input=data, candidates=original, unique=len(cells), resumed=len(prior),
                 executed=sum(r['executed'] for r in rows), states=Counter(r['status'] for r in rows),
                 workers=a.workers, affinity=sorted(os.sched_getaffinity(0)), system=platform.platform(),
                 preparation_s=prepared, process_s=process_end-prepared,
                 index_s=sum(s.index_s for s in streams), launches=sum(s.starts for s in streams),
                 kernel_s=sum(r['run_s'] for r in fresh), kernel_cpu_s=sum(r['kernel_cpu_s'] for r in fresh),
                 native_peak_kib=max((r['rss_kb'] for r in fresh), default=0),
                 write_s=writing+elapsed()-process_end, cpu_s=cpu()-cpu0, elapsed_s=elapsed())
    if ask:
        decision = choose(rows, limits, len(cells))
        save(a.out/'decision.json', decision)
        stats.update(decision)
    elif a.action == 'run':
        stats['result'] = {k:rows[0][k] for k in FIELDS if k in rows[0]}
    save(a.out/'run.json', stats)
    return stats
