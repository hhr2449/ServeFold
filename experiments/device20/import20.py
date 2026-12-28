"""Import local ServeFold G1-G4 archives. Rebuild G2 router input from received messages."""
import argparse
import csv
from pathlib import Path
from estimate20 import digest, real_records, stamp, store, unpack


def replay(case, engines, writer):
    reports = case['reports']
    for j, worker in enumerate(engines):
        messages = [m for m in reports if m[1] == j]
        assert len(messages) == len(worker['frames'])
        for (received, _, sampled, keys, done), frame in zip(messages, worker['frames']):
            assert frame['end'] <= sampled <= received
            assert all(0 <= n <= 8 for n in keys.values())
            assert sorted(done) == sorted(int(i) for i, r in worker['records'].items()
                                          if r['response'][-1] == frame['end'])
    active = [set(), set()]
    keys = [{}, {}]
    samples = [0, 0]
    rows = engines[0]['rows']
    assert rows == engines[1]['rows'] and len(rows) == len(case['decisions'])
    tick = 0
    prefix, feedback = [], []
    sent_count = [0, 0]
    for i, d in enumerate(case['decisions']):
        while tick < len(reports) and reports[tick][0] <= d['sent']:
            _, j, samples[j], keys[j], done = reports[tick]
            for k in done:
                active[j].remove(k)
            tick += 1
        visible = [v.get(str(rows[i][3]), 0) for v in keys]
        load = list(map(len, active))
        assert i == d['id'] and (samples, visible, load) == (d['sample'], d['visible'], d['active'])
        def choose(hits, queue):
            if case['policy'] == 'rr':
                return i % 2
            return min(range(2), key=lambda j: (-hits[j] if case['policy'] == 'kv' else 0, queue[j]))
        proposed = choose(visible, load)
        owner = case['override'] if i == 2 and case['override'] is not None else proposed
        assert (proposed, owner) == (d['proposed'], d['actual'])
        record = engines[owner]['records'][str(i)]
        assert case['base'] + rows[i][0] == d['planned'] <= d['sent'] <= record['enqueue_start']
        no_cache = choose([0, 0], load)
        no_feedback = choose([0, 0], sent_count)
        if no_cache != proposed:
            prefix.append(i)
        if no_feedback != proposed:
            feedback.append(i)
        writer.writerow([case['name'], i, d['planned'], d['sent'], *samples, *load, *visible,
                         proposed, owner, no_cache, no_feedback])
        active[owner].add(i)
        sent_count[owner] += 1
    for _, j, _, _, done in reports[tick:]:
        for k in done:
            active[j].remove(k)
    assert not any(active)
    return dict(reports=len(reports), dispatches=len(rows), cache_effect_ids=prefix,
                feedback_effect_ids=feedback, per_engine=sent_count)


def ingest(src, out):
    data = unpack(src)
    assert 'done' in data
    out.mkdir()
    dual = 'aliases' in data['done']
    clocks = 'tp2' if 'meta' in data and data['meta']['cfg']['tensor_parallel_size'] == 2 else 'tp1'
    cases = {}
    with (out/'dispatch.csv').open('x', newline='') as f, (out/'requests.csv').open('x', newline='') as g:
        routes, requests = csv.writer(f), csv.writer(g)
        routes.writerow('case id planned_ns sent_ns sample0 sample1 active0 active1 visible0 visible1 proposed actual no_cache no_feedback'.split())
        requests.writerow('case owner id pages prompt output prefix arrival_ns first_step_ns first_ns finish_ns cached preempt computed'.split())
        for name, row in sorted(data.items()):
            if dual:
                if 'decisions' not in row:
                    continue
                engines = [data[name+'-'+a] for a in data['done']['aliases']]
                result = replay(row, engines, routes)
            else:
                if 'frames' not in row or name.startswith('warm'):
                    continue
                engines = [row]
                result = {}
            n = 0
            for j, worker in enumerate(engines):
                assert worker['frames'][-1]['final_free'] == worker['pages']
                for i, r in sorted(real_records(worker).items()):
                    requests.writerow([name, j, i, worker['pages'], *worker['rows'][i][1:], *r])
                    n += 1
            assert n == len(engines[0]['rows'])
            cases[name] = dict(requests=n, steps=sum(len(w['frames']) for w in engines), **result)
    assert cases
    store(out/'index.json', dict(version=1, origin=digest(src), generated=stamp(), cases=cases,
          role='dual' if dual else clocks, outputs={p.name:digest(p) for p in out.glob('*.csv')}))
    print(src, len(cases), sum(r['requests'] for r in cases.values()), sum(r['steps'] for r in cases.values()))
    if dual:
        for name, r in cases.items():
            print(name, r['cache_effect_ids'], len(r['feedback_effect_ids']), r['reports'])


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('archive', type=Path)
    p.add_argument('out', type=Path)
    args = p.parse_args()
    ingest(args.archive, args.out)
