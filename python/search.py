"""Canonical decision order, bounded streaming search and reusable evidence."""
import csv
import hashlib
import json
import os
import platform
import resource
import subprocess
import time
from collections import Counter, defaultdict
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from version20 import VERSION
from engine import CORE, MEASURES, MEMORY, Stream, absolute, binary, certificate, group, resolve
from workload import AXES, bounds, candidates, digest, inspect, pack_csv

VALID = ('complete', 'reused', 'tile_reuse')
FIELDS = ('ordinal pages batch budget chunk policy status executed reason source proof_peak proof_free '
          'page_size admission clock atomic_prefill n done cancel delivered tokens_per_s requests_per_s p90_ttft_ns p90_e2e_ns p90_queue_ns p90_tpot_numerator_ns p90_tpot_denominator first_send_ns last_send_ns last_finish_ns finish_ns drain_ns '
          'initial_hits hit preempt redo_tokens reprocessed computed admissions generated steps '
          'reclaim requested_engine resolved_engine dispatch_reason fallback_reason mode selected apc '
          'peak_live min_free failed iterations jump_steps fill_rounds run_s kernel_cpu_s rss_kb '
          'simulated_requests reused_requests capacity_requests rollbacks elapsed_s input_sha256 experiment_id candidates').split()+MEMORY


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
    unresolved = [r['ordinal'] for r in uncertain if r['status'] != 'unneeded']
    if best:
        best = {k:best[k] for k in (*AXES, 'ordinal','n','done','p90_ttft_ns','finish_ns','drain_ns','status')}
    return dict(decision='unknown' if unknown else 'optimal' if best else 'infeasible',
                best=best, feasible_seen=len(feasible), candidates=expected,
                unresolved=unresolved, missing=expected-len(rows),
                limits_ns={'p90_ttft_ns': limits[0], limits[1]: limits[2]})


def pick(path, limits):
    with path.open(encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    if not rows or any(r['status'] not in (*VALID,'failed','pending') for r in rows):
        raise ValueError('pick requires full metrics, not a decision log')
    if len({(r['input_sha256'], r['experiment_id'], r['candidates']) for r in rows}) != 1:
        raise ValueError('inconsistent surfaces')
    if len({int(r['ordinal']) for r in rows}) != len(rows):
        raise ValueError('duplicate ordinal')
    for r in rows:
        for k in (*AXES[:-1], 'ordinal'):
            r[k] = int(r[k])
        if r['status'] in VALID:
            for k in ('n','done','p90_ttft_ns','finish_ns','drain_ns'):
                r[k] = int(r[k])
            if r['done'] != r['n'] or r['n'] <= 0 or min(r['p90_ttft_ns'],r['finish_ns'],r['drain_ns']) < 0:
                r['status'] = 'failed'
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
    info = binary(a).with_suffix('.build.txt')
    source_hash = digest(a.trace)
    return dict(protocol=1, version=VERSION, trace=source_hash, kvt=source_hash if trace == a.trace.resolve() else digest(trace), input=data,
                executable=digest(binary(a)), driver={p.name:digest(p) for p in files},
                build=info.read_text() if info.exists() else '', python=platform.python_version(),
                profile=digest(a.profile) if a.profile else a.clock, cancel=digest(a.cancel) if a.cancel else None,
                metrics='ns/nearest-rank/first-send-or-last-send', candidates=cells,
                options={k:v for k,v in vars(a).items() if k not in
                         ('out','resume','grid','subset','trace','profile','cancel','ttft_ms','drain_s','finish_s','seconds')},
                limits=list(limits) if limits else None)


def row_digest(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def reload_log(path, manifest, a, experiment_id):
    cells = manifest['candidates']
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
            checksum = r.pop('row_sha256')
            if row_digest(r) != checksum:
                raise ValueError(f'damaged checkpoint row {i}')
            if i in seen or any(r[k] != v for k,v in expected[i].items() if k != 'fallback_reason'):
                raise ValueError(f'invalid checkpoint row {i}')
            if (r['input_sha256'] != manifest['trace'] or r['candidates'] != len(cells)
                    or r['experiment_id'] != experiment_id):
                raise ValueError(f'inconsistent checkpoint for {i}')
            if r['status'] == 'failed':
                continue
            if r['status'] in VALID:
                if (r['done'] != r['n'] or r['n'] != manifest['input']['requests']
                        or r['delivered'] != manifest['input']['output_tokens']
                        or min(r[k] for k in MEASURES if k != 'reprocessed') < 0):
                    raise ValueError(f'incomplete checkpoint for {i}')
                if r['tiled']:
                    end = 0
                    for offset, count, source, high, low, failed, evicted, now in r['proof']:
                        owner = expected[source]
                        if (offset != end or count <= 0 or source != i and source not in seen
                                or owner['chunk'] != r['chunk'] or group(owner) != group(r)
                                or not 0 < high <= r['batch'] <= owner['batch']
                                or owner['pages'] > r['pages']
                                or owner['pages'] < r['pages'] and (failed or evicted)):
                            raise ValueError(f'invalid tile certificate for {i}')
                        end += count
                    if not r['rollbacks'] and end != r['n']:
                        raise ValueError(f'incomplete tiles for {i}')
                if r['status'] == 'reused':
                    proof = certificate(expected[i], [seen[r['source']]], a)
                    if not proof or any(r[k] != v for k,v in proof.items()):
                        raise ValueError(f'unsupported reuse for {i}')
            elif a.action != 'ask' or r['status'] not in ('early_reject', 'bound'):
                raise ValueError(f'unexpected checkpoint status for {i}')
            elif r.get('reason') == 'rejected_prefix':
                proof = certificate(expected[i], [seen[r['source']]], a)
                if not proof or any(r[k] != v for k,v in proof.items()):
                    raise ValueError(f'unsupported prefix for {i}')
            if a.requests and digest(path.parent/f'requests_{i}.csv') != r['requests_sha256']:
                raise ValueError(f'changed request dump {i}')
            seen[i] = r
    return seen


def grant(c):
    return min(c['budget'], c['chunk'] or c['budget'])


def execute(a, limits):
    start, cpu0 = time.perf_counter(), cpu()
    elapsed = lambda: time.perf_counter()-start
    if not binary(a).is_file():
        if (CORE.parents[1]/'bundle.json').exists():
            raise ValueError(f'{binary(a).name} is missing. Check the installation with ServeFold.pyz PREFIX --check or reinstall the full bundle in a new directory.')
        target = 'make '+str(binary(a).relative_to(CORE.parents[1]))
        raise ValueError(f'run {target} in the ServeFold source directory first')
    original, grid = candidates(a)
    a.out.mkdir(parents=True, exist_ok=a.resume)
    trace = a.trace.resolve()
    extra = {}
    data = None
    def metadata(*args, stdin=None):
        r = subprocess.run([binary(a), *args], input=stdin, capture_output=True, text=True)
        if r.returncode:
            raise ValueError(r.stderr.strip())
        return json.loads(r.stdout)
    if trace.suffix == '.csv':
        trace = (a.out/'input.kvt').resolve()
        stage = trace.with_suffix('.tmp')
        with a.trace.open('rb') as f:
            azure = f.readline().strip() == b'TIMESTAMP,ContextTokens,GeneratedTokens'
        if azure:
            data = metadata('--azure16', a.trace, stage, str(int(a.apc != 'off')))
        else:
            extra = pack_csv(a.trace, stage, int(a.apc != 'off'), binary(a), a.page_size)
        if a.resume and digest(stage) != digest(trace):
            raise ValueError('different input on resume')
        stage.replace(trace)
    elif trace.suffix != '.kvt':
        raise ValueError('use .csv or .kvt')
    if data is None:
        with trace.open('rb') as f:
            header = f.read(20)
        if a.engine in ('stream','adaptive') and len(header)==20 and header[8:16]==bytes(8):
            data = metadata('--inspect16', trace, str(header[4]))
        else:
            data = inspect(trace, a.page_size)
        data.update(extra)
    if a.cancel:
        with a.cancel.open(encoding='utf-8-sig', newline='') as f:
            events = [(int(r['cancel_ns']), int(r['id'])) for r in csv.DictReader(f)]
        if not events or len({j for _,j in events}) != len(events):
            raise ValueError('expected one cancellation per specified id')
        if any(not 0 <= t < 2**63 or not 0 <= j < data['requests'] for t,j in events):
            raise ValueError('invalid id or cancel_ns')
        (a.out/'cancel.txt').write_text(''.join(f'{j} {t}\n' for t,j in sorted(events)))
    if a.apc and data['apc'] != int(a.apc == 'on'):
        raise ValueError('APC contradicts the KVT1 header')
    cells = [resolve(a, data, c) for c in grid]
    manifest = fingerprint(a, data, cells, trace, limits)
    experiment_id = hashlib.sha256(json.dumps(manifest,sort_keys=True).encode()).hexdigest()
    frozen = a.out/'manifest.json'
    journal = a.out/'metrics.jsonl'
    if a.resume:
        if json.loads(frozen.read_text()) != manifest:
            raise ValueError('resume needs the same input, executable, driver, cells and settings')
        seen = reload_log(journal, manifest, a, experiment_id)
    else:
        save(frozen, manifest)
        seen = {}
    prior = set(seen)
    ask = a.action == 'ask'
    static = {}
    if ask and not a.no_bound:
        grants = {grant(c) for c in cells if c['proof_domain']}
        if grants:
            if a.engine in ('adaptive','stream'):
                floors = metadata('--bounds16', trace, stdin=' '.join(map(str,sorted(grants))))
                static = {g:(x,y,visits,front) for g,x,y,visits,front in floors['grants']}
            else:
                static = bounds(trace, grants)
    prepared = elapsed()
    streams = [Stream(a, data, trace, limits) for _ in range(a.workers)]
    stats = dict(peak_rss_kib=rss('self'))
    def proof_key(c):
        if a.grant_reuse:
            return (None if a.policy_reuse else c['policy'],
                    None if not data['shared_ids'] and a.admission=='grant' else c['pages'])
        key = c['budget'] if c['width_domain'] and a.policy_reuse else group(c)
        return key, c['chunk'], c['pages'] if c['width_domain'] else None

    def source(r):
        if a.grant_reuse:
            return r['status'] in ('complete', 'early_reject')
        return (r['proof_domain'] or r['width_domain']) and r['status'] == 'complete'

    sources = defaultdict(list)
    for r in seen.values():
        if source(r):
            sources[proof_key(r)].append(r)
    cutoff = min((rank(r) for r in seen.values() if ask and satisfies(r, limits)), default=None)
    todo = [c for c in cells if c['ordinal'] not in seen]
    if ask:
        todo.sort(key=rank)
    elif a.grant_reuse:
        todo.sort(key=lambda c: (c['policy'],-c['pages'],-c['batch'],-c['budget'],
                                 -(c['chunk'] or 2**31-1), c['ordinal']))
    else:
        todo.sort(key=lambda c: (group(c), c['chunk'], c['pages'], -c['batch'], c['ordinal']))
    # Assign each stream one contiguous slice to amortize native startup.
    n = (len(todo)+a.workers-1)//a.workers
    partitions = [todo[j*n:(j+1)*n] for j in range(a.workers)]
    writing = 0.
    errors = []
    with journal.open('a', buffering=1) as log:
        def record(r):
            nonlocal cutoff, writing
            begin = elapsed()
            r.update(elapsed_s=begin, input_sha256=manifest['trace'], experiment_id=experiment_id, candidates=len(cells))
            if a.requests and r['status'] in VALID:
                r['requests_sha256'] = digest(a.out/f"requests_{r['ordinal']}.csv")
            log.write(json.dumps(dict(r, row_sha256=row_digest(r)), separators=(',', ':'))+'\n')
            seen[r['ordinal']] = r
            if source(r):
                sources[proof_key(r)].append(r)
            if ask and satisfies(r, limits) and (cutoff is None or rank(r) < cutoff):
                cutoff = rank(r)
            writing += elapsed()-begin

        def plan(c):
            if static and c['proof_domain']:
                x,y,*visits = static[grant(c)]
                if visits:
                    b,q = c['batch'],c['budget']
                    rounds = max((floors['tokens']+q-1)//q, (visits[0]+b-1)//b)
                    prefix = max((floors['pre_tokens']+q-1)//q,(visits[1]+b-1)//b)
                    x = max(x, floors['pre_work']+5000000*prefix-floors['span'])
                    y = max(y, floors['cut'], floors['first']+floors['total']+5000000*rounds)
                if x > limits[0] or y > absolute(data, limits):
                    return dict(c, status='bound', executed=False, reason='private_clock',
                                ttft_bound=x, absolute_end_bound=y)
            if a.grant_reuse or a.policy_reuse or not (a.no_batch_reuse and a.no_capacity_reuse):
                return certificate(c, sources[proof_key(c)], a)

        def collect(cell, fn, *args):
            try:
                r = fn(*args)
            except (OSError, RuntimeError, json.JSONDecodeError) as error:
                errors.append(str(error))
                r = dict(cell, status='failed', executed=False, reason=str(error))
            record(r)

        with ExitStack() as stack:
            for stream in streams:
                stack.callback(stream.close)
            with ThreadPoolExecutor(max_workers=a.workers) as pool:
                for i in range(n):
                    if a.seconds and elapsed() >= a.seconds:
                        break
                    pending = {}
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
                            collect(cell, stream.run, cell)
                        else:
                            pending[pool.submit(stream.run, cell)] = cell
                    for future in as_completed(pending):
                        collect(pending[future], future.result)
                    peak = rss('self') + sum(rss(s.proc.pid) for s in streams if s.proc)
                    stats['peak_rss_kib'] = max(stats['peak_rss_kib'], peak)
                    if cutoff or errors:
                        break
    process_end = elapsed()
    rows = []
    for c in cells:
        if c['ordinal'] in seen:
            rows.append(seen[c['ordinal']])
        else:
            state = 'unneeded' if cutoff and rank(c) > cutoff else 'pending'
            rows.append(dict(c, status=state, executed=False, candidates=len(cells),
                             input_sha256=manifest['trace'], experiment_id=experiment_id))
    with (a.out/('decision.csv' if ask else 'surface.csv')).open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)
    fresh = [r for i,r in seen.items() if i not in prior and 'run_s' in r]
    stats.update(start_monotonic_s=start, input=data, candidates=original, unique=len(cells), resumed=len(prior),
                 executed=sum(r['executed'] for r in rows), states=Counter(r['status'] for r in rows),
                 simulated_requests=sum(r.get('simulated_requests', r.get('done',0)) for r in fresh),
                 tile_reused_requests=sum(r.get('reused_requests',0) for r in fresh if not r.get('rollbacks')),
                 workers=a.workers, affinity=sorted(os.sched_getaffinity(0)), system=platform.platform(),
                 preparation_s=prepared, process_s=process_end-prepared,
                 index_s=sum(s.index_s for s in streams), launches=sum(s.starts for s in streams),
                 kernel_s=sum(r['run_s'] for r in fresh), kernel_cpu_s=sum(r['kernel_cpu_s'] for r in fresh),
                 rss_scope='simultaneous /proc RSS sampled at wave boundaries',
                 native_peak_kib=max((r['rss_kb'] for r in fresh), default=0),
                 write_s=writing+elapsed()-process_end, cpu_s=cpu()-cpu0, elapsed_s=elapsed())
    if ask:
        decision = choose(rows, limits, len(cells))
        save(a.out/'decision.json', decision)
        stats.update(decision)
    elif a.action == 'judge':
        stats['pass'] = rows[0]['status']=='pass'
        stats['limits_ns'] = list(limits)
    elif a.action == 'run':
        stats['result'] = {k:rows[0][k] for k in FIELDS if k in rows[0]}
    save(a.out/'run.json', stats)
    if errors:
        raise RuntimeError(errors[0])
    return stats
