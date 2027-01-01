"""End-to-end AgentX delivery with one fixed policy, per-request queries and deployment selection."""
from time import perf_counter_ns as clock
START = clock()
import argparse
import json
import os
from pathlib import Path
import resource
import subprocess
import sys

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2] / 'python')]
from bench24 import CONTRACT, FIELDS, save
from plan24 import MENU, settings
from windows24 import load_tree, sha
from pdcompare24 import requests_view, replay_view, earliest_event, need

SEMANTICS = dict(CONTRACT, d_reservation='poll', p_release='step')
REPEAT = dict(inflight_kv='repeat', host_pages=0, cache=['local',0])
TASKS = {'query': {'query': (4096, 16384)}, 'choose': MENU}


def counters():
    me, kids = [resource.getrusage(k) for k in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)]
    return (round(1e9 * (me.ru_utime + me.ru_stime + kids.ru_utime + kids.ru_stime)),
            me.ru_nvcsw + kids.ru_nvcsw, me.ru_nivcsw + kids.ru_nivcsw)


def costs(begin):
    return dict(zip(('cpu_ns','voluntary','involuntary'), (y-x for x,y in zip(begin, counters()))))


def io_counts():
    # Linux accounts for children collected by this process. Cached reads count in rchar.
    return {k:int(v) for k,v in (line.split(':') for line in Path('/proc/self/io').read_text().splitlines())}


def base_job(tree, cfg):
    from agent_pd import live
    job = live(tree, 1, 1, True, grouped=True)
    need(all(job[k] == cfg[k] for k in ('p','d','route','wire','slo')), 'different base pricing')
    job.update(cfg, observability='requests', audit=False)
    return job


def native_menu(spec):
    if 'wire_clock' not in spec:
        return spec['menu']
    return {k:dict(v, wire=dict(v['wire'], clock=spec['wire_clock'])) for k,v in spec['menu'].items()}


def answer(meta, spec, candidates):
    cells = {}
    for name, records in candidates.items():
        rows = []
        order = lambda k: tuple(map(int, k.split(':')[1::2]))
        for key in sorted(records, key=order):
            x = records[key]
            need(x['p_work'] + x['p_reuse'] == x['prompt'] and x['output'] > 0, 'incomplete work')
            passed = (x['first'] - x['arrival'] <= spec['base']['slo']['ttft_ns']
                      and x['finish'] - x['arrival'] <= spec['base']['slo']['e2e_ns'])
            rows.append(dict(id=key, attempt=0, status='success', passed=passed,
                             prompt=x['prompt'], output=x['output'], **{k:x[k] for k in FIELDS}))
        cells[name] = dict(passed=sum(r['passed'] for r in rows), drain_ns=max(r['finish'] for r in rows),
                           settings=spec['menu'][name], rows=rows)
    scores = {k:(-v['passed'], v['drain_ns']) for k,v in cells.items()}
    result = dict(input=meta, base=spec['base'], cells=cells,
                  winners=sorted(k for k in scores if scores[k] == min(scores.values())))
    if 'wire_clock' in spec:
        result['wire_clock'] = spec['wire_clock']
    return result


def choose_together(spec, index, totals):
    best = min((-v['passed'],v['sum_drain_ns']) for v in totals.values())
    return dict(inputs=index, settings=spec, totals=totals,
                winners=sorted(k for k,v in totals.items() if (-v['passed'],v['sum_drain_ns']) == best))


def worker(arm, task, root, lib):
    sys.path.insert(0, str(lib / 'python'))
    sys.path.extend(p for p in os.environ.get('PYTHONPATH','').split(os.pathsep) if p)
    work = root / task / arm
    work.mkdir()
    io = io_counts()
    before = clock()
    import agent_pd
    if arm == 'aisim':
        from aisim import _runtime
        call = _runtime.run_replay_json
    else:
        import servefold
        call = servefold.live24 if task == 'query' else servefold.batch24
    imported = clock()
    spec = json.loads((root / task / 'spec.json').read_bytes())
    index = json.loads((root / 'inputs/index.json').read_bytes())
    cfg, menu = spec['base'], native_menu(spec)
    if spec.get('combined'):
        totals = {k:dict(requests=0, passed=0, sum_drain_ns=0) for k in menu}
    data = dict(entry_ns=START, standard_ns=before-START, import_ns=imported-before,
                setup_ns=clock()-imported, windows=[])
    for meta in index:
        tick = counters()
        start = clock()
        i = str(meta['row'])
        dest = work / i
        dest.mkdir()
        source = root / 'inputs' / (i + '.jsonl')
        if arm == 'aisim':
            jobs = {k:json.dumps(agent_pd.replay(cfg | v, source, True, True)) for k,v in menu.items()}
        else:
            base = base_job(json.loads(source.read_bytes()), cfg)
            if task == 'choose':
                plan = dict(schema='ServeFold.batch24/1', base=base,
                            candidates=[dict(name=k, set=v) for k,v in menu.items()])
            else:
                plan = base | menu['query']
        prepared = clock()
        if arm == 'aisim':
            receipts = {k:call(v) for k,v in jobs.items()}
        else:
            native = dest / 'native'
            report = call(plan, native, implementation='fast')
            need(report['status'] == 'complete', f'incomplete native run {native}')
        returned = clock()
        if arm == 'aisim':
            results = {k:replay_view(json.loads(v), play=meta['play']) for k,v in receipts.items()}
        else:
            results = {k:requests_view(native / 'arms' / k if task == 'choose' else native,
                                       base['requests']) for k in menu}
        delivered = answer(meta, spec, results)
        save(dest / 'answer.json', delivered)
        if spec.get('combined'):
            for name, cell in delivered['cells'].items():
                totals[name]['requests'] += len(cell['rows'])
                totals[name]['passed'] += cell['passed']
                totals[name]['sum_drain_ns'] += cell['drain_ns']
        end = clock()
        data['windows'].append(dict(row=meta['row'], prepare_ns=prepared-start, native_ns=returned-prepared,
                                    export_ns=end-returned, wall_ns=end-start, ready_ns=end, **costs(tick)))
    if spec.get('combined'):
        before = clock()
        save(work / 'choice.json', choose_together(spec, index, totals))
        data['decision_ns'] = clock()-before
    data['self_peak_kib'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    data['child_peak_kib'] = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    data['linux_io'] = {k:v-io[k] for k,v in io_counts().items()}
    data['end_ns'] = clock()
    print(json.dumps(data))


def inspect(root, task, index, reference=None):
    report = {}
    spec = json.loads((root / task / 'spec.json').read_bytes())
    if reference:
        prior = json.loads((reference / task / 'audit.json').read_bytes())
    for meta in index:
        i = meta['row']
        tree, users = load_tree(root / f'inputs/{i}.jsonl', i, {i:meta['sha256']})
        expected = [(u['id'],u['p'],u['d']) for u in users]
        need(tree['id'] == meta['play'], 'source play changed')
        raw = [(base / task / arm / str(i) / 'answer.json').read_bytes()
               for base,arm in [(root,'sf'),(reference or root,'aisim')]]
        pair = list(map(json.loads, raw))
        clocks = [spec.get('wire_clock'), None if reference else spec.get('wire_clock')]
        need([obj.get('wire_clock') for obj in pair] == clocks, 'wrong clock profile')
        if reference:
            profile = {k:v for k,v in spec['base'].items() if k != 'd_order'}
            need(sha(raw[1]) == prior[str(i)]['sha256'][1] and pair[1]['base'] == SEMANTICS
                 and profile == SEMANTICS | REPEAT, 'different archived control')
        for obj, base in zip(pair, [spec['base'], SEMANTICS if reference else spec['base']]):
            need(obj['input'] == meta and obj['base'] == base
                 and obj['cells'].keys() == spec['menu'].keys(), 'different input or candidate set')
        equal = raw[0] == raw[1] if not reference else all(pair[0][k] == pair[1][k] for k in ('cells','winners'))
        line = dict(equal=equal, scope='archived cells and winners' if reference else 'all bytes',
                    sha256=list(map(sha,raw)), n=len(users),
                    winners=[x['winners'] for x in pair], cells={})
        for k,v in spec['menu'].items():
            cells = [o['cells'][k] for o in pair]
            for cell in cells:
                need(cell['settings'] == v and [(r['id'],r['prompt'],r['output']) for r in cell['rows']]
                     == expected, f'different population at {i}/{k}')
            a,b = [{r['id']:r for r in c['rows']} for c in cells]
            changes = {key:sum(a[n][key] != b[n][key] for n in a) for key in next(iter(a.values()))}
            line['cells'][k] = dict(passed=[c['passed'] for c in cells], drain_ns=[c['drain_ns'] for c in cells],
                                    changed=sum(a[n] != b[n] for n in a),
                                    fields={f:n for f,n in changes.items() if n}, first=earliest_event(a,b))
        report[i] = line
        print(task, i, line['equal'], line['winners'], [c['changed'] for c in line['cells'].values()])
    save(root / task / 'audit.json', report)
    if spec.get('combined'):
        decisions = []
        for side, arm in enumerate(('sf','aisim')):
            totals = {}
            for name in spec['menu']:
                cells = [line['cells'][name] for line in report.values()]
                totals[name] = dict(requests=sum(line['n'] for line in report.values()),
                                    passed=sum(c['passed'][side] for c in cells),
                                    sum_drain_ns=sum(c['drain_ns'][side] for c in cells))
            raw = (root / task / arm / 'choice.json').read_bytes()
            need(json.loads(raw) == choose_together(spec, index, totals), 'inconsistent combined choice')
            decisions.append(raw)
        save(root / task / 'combined.json',
             dict(equal=decisions[0] == decisions[1], all_windows_equal=all(v['equal'] for v in report.values()),
                  sha256=list(map(sha,decisions))))


def launch(source, lib, root, *, repeat=False, reference=None, d_order=None, combined=False, wire_clock=None):
    need(len(os.sched_getaffinity(0)) == 1 and __debug__, 'pin one CPU and retain assertions')
    need(not reference or repeat, 'archived G22 control requires --repeat')
    need(not (combined and reference), 'combined choice needs both live engines')
    root.mkdir()
    (root / 'inputs').mkdir()
    index = json.loads((source / 'index.json').read_bytes())
    save(root / 'inputs/index.json', index)
    for item in index:
        name = str(item['row']) + '.jsonl'
        raw = (source / name).read_bytes()
        need(sha(raw) == item['sha256'], 'input digest mismatch ' + name)
        (root / 'inputs' / name).write_bytes(raw)
    ledger = dict(python=sys.version, cpu=list(os.sched_getaffinity(0)), nice=os.nice(0),
                  input_bytes=sum(p.stat().st_size for p in (root/'inputs').iterdir()),
                  archived_aisim=bool(reference), version=json.loads((lib/'bundle.json').read_bytes())['version'],
                  bundle=sha((lib / 'bundle.json').read_bytes()), script=sha(HERE.read_bytes()), runs=[])
    tasks = {'choose': MENU} if combined else TASKS
    for task, menu in tasks.items():
        folder = root / task
        folder.mkdir()
        # Preserve menu order in the configuration sent to both engines.
        spec = dict(base=SEMANTICS | REPEAT if repeat else SEMANTICS,
                    menu={k:settings(*v) for k,v in menu.items()})
        if d_order:
            spec['base'] = dict(spec['base'], d_order=d_order)
        if combined:
            spec['combined'] = True
        if wire_clock:
            spec['wire_clock'] = wire_clock
        (folder / 'spec.json').write_text(json.dumps(spec))
        order = ('aisim','sf') if task == 'query' else ('sf','aisim')
        for arm in (('sf',) if reference else order):
            command = [sys.executable, '-I', '-B', str(HERE), 'worker', arm, task, str(root), str(lib)]
            tick = counters()
            start = clock()
            proc = subprocess.run(command, cwd=root, capture_output=True)
            end = clock()
            usage = costs(tick)
            (folder / (arm+'.log')).write_bytes(proc.stderr)
            if proc.returncode:
                sys.stderr.buffer.write(proc.stderr)
                proc.check_returncode()
            data = json.loads(proc.stdout)
            data.update(task=task, arm=arm, wall_ns=end-start, startup_ns=data.pop('entry_ns')-start,
                        exit_ns=end-data.pop('end_ns'), **usage)
            for item in data['windows']:
                item['ready_ns'] -= start
            files = [p for p in (folder / arm).rglob('*') if p.is_file()]
            data.update(files=len(files), bytes=sum(p.stat().st_size for p in files))
            ledger['runs'].append(data)
            save(root / 'timing.json', ledger)
            print(task, arm, end-start, usage, flush=True)
        inspect(root, task, index, reference)


if __name__ == '__main__':
    if sys.argv[1:2] == ['worker']:
        worker(*sys.argv[2:4], *map(Path,sys.argv[4:]))
    else:
        p = argparse.ArgumentParser(description=__doc__)
        p.add_argument('source', type=Path)
        p.add_argument('libexec', type=Path)
        p.add_argument('out', type=Path)
        p.add_argument('--repeat', action='store_true', help='only reuse published D prefixes')
        p.add_argument('--combined', action='store_true', help='only run the menu and choose one deployment across all windows')
        p.add_argument('--d-order', choices=['ready','reserve','arrival'],
                       help='choose among ready D requests on installations with this option')
        p.add_argument('--wire-clock', choices=['q24','fractional'],
                       help='ServeFold link accounting for every candidate on supporting builds')
        p.add_argument('--g22', type=Path, help='read the archived G22 AISim answers without retiming the peer')
        args = p.parse_args()
        launch(args.source.resolve(), args.libexec.resolve(), args.out.resolve(),
               repeat=args.repeat, reference=args.g22.resolve() if args.g22 else None,
               d_order=args.d_order, combined=args.combined, wire_clock=args.wire_clock)
