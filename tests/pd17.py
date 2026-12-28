"""PD differential check against a literal page and round event loop."""
import csv
import json
import random
import subprocess
import sys
import tempfile
from collections import Counter, OrderedDict, deque
from fractions import Fraction
from math import ceil
from pathlib import Path
from types import SimpleNamespace as State

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'python'))
import pd

BINARY = Path(sys.argv[1]).resolve() if len(sys.argv) == 2 else ROOT/'bin'/'servefold-pd'


def oracle(config, data):
    """Keep physical ownership sets, emit each page completion and retry every head."""
    pp = [State(**w, running=[], held={}, wait=deque(), end=None, jobs=set()) for w in config['prefill']]
    dd = [State(**w, running=[], wait=deque(), ready=deque(), end=None, jobs=set(),
                claims={}, shared={}, idle=OrderedDict()) for w in config['decode']]
    requests, events, result, dma = deque(), [], [], deque()
    channels = config.get('channels', 1)
    pending, active, clock = deque(), [], 0
    route = config['route']
    tail = routed = 0
    uses = Counter(path[:i+1] for *_, path in data for i in range(len(path)))
    # Group consecutive shared identities with identical sets of users.
    for i, (t, p, o, labels) in enumerate(data):
        keys = [labels[:k+1] for k in range(len(labels)) if uses[labels[:k+1]] > 1 and config['reuse']]
        groups = []
        for k in keys:
            if not groups or uses[groups[-1][-1]] != uses[k]:
                groups.append([])
            groups[-1].append(k)
        requests.append(State(id=i, send=t, p=p, o=o, pages=(p+15)//16, full=(p+o+14)//16, groups=groups,
                              cursor=0, remaining=o-1, target=-1, reserve=-1, start=-1, ready=-1,
                              decode=-1, hits=0, payload=0))

    def emit(*args):
        events.append(' '.join(map(str, (now, *args))))

    def finish(j):
        emit('F', j.id)
        result.append([j.id, j.src, j.target, j.send, j.admit, j.first, j.reserve, j.start,
                       j.ready, j.decode, now, j.hits, j.payload])

    def matches(d, j):
        keys = []
        for group in j.groups:
            if group[0] not in d.shared:
                break
            keys.extend(group)
        return keys

    def choose(nodes, n, seq, req=None):
        choices = [k for k, a in enumerate(nodes) if a.pages >= n]
        if route == 'rr':
            return min(choices, key=lambda k: (k-seq) % len(nodes))
        return min(choices, key=lambda k: (-len(matches(nodes[k], req)) if route == 'cache' and req else 0,
                                            len(nodes[k].jobs), k))

    def commit(j):
        d = dd[j.target]
        for group in j.groups:
            d.idle.pop(group[0], None)
            for k in group:
                d.shared.setdefault(k, set()).add(j.id)
        d.ready.append(j)
        emit('C', j.id)

    def physical(d):
        # A pending copy occupies its own receiver slot until commit.
        anon = sum(j.full-sum(j.id in d.shared.get(k, ()) for g in j.groups for k in g)
                   for j in d.claims.values())
        return anon+len(d.shared)

    while len(result) < len(data):
        candidates = [x.end for x in pp+dd if x.end is not None]
        if requests:
            candidates.append(requests[0].send)
        if dma:
            candidates.append(dma[0][0])
        if active:
            candidates += [clock+ceil(j.left*len(active)) for j in active]
        now = min(candidates)
        for d in dd:
            if d.end != now:
                continue
            d.end = None
            for j in list(d.running):
                j.remaining -= 1
                if j.remaining:
                    continue
                d.running.remove(j)
                d.jobs.remove(j.id)
                del d.claims[j.id]
                for group in reversed(j.groups):
                    for k in group:
                        d.shared[k].remove(j.id)
                    if not d.shared[group[0]]:
                        d.idle[group[0]] = group
                finish(j)
        if dma and dma[0][0] == now:
            _, j, offset = dma.popleft()
            s = pp[j.src]
            if config['release'] == 'page':
                s.held[j.id].remove(offset)
            if offset+1 == j.pages:
                del s.held[j.id]
                s.jobs.remove(j.id)
                commit(j)
        if active:
            share = Fraction(now-clock, len(active))
            for j in list(active):
                j.left -= share
                if j.left > 0:
                    continue
                s = pp[j.src]
                if config['release'] == 'page':
                    s.held[j.id].remove(j.offset)
                j.offset += 1
                j.left += config['page_ns']
                if j.offset == j.pages:
                    active.remove(j)
                    del s.held[j.id]
                    s.jobs.remove(j.id)
                    j.ready = now
                    commit(j)
        clock = now
        for s in pp:
            if s.end != now:
                continue
            s.end = None
            for j in list(s.running):
                if j.cursor < j.p:
                    continue
                s.running.remove(j)
                j.first = now
                if j.o == 1:
                    del s.held[j.id]
                    s.jobs.remove(j.id)
                    emit('T', j.id, -1)
                    finish(j)
                    continue
                j.target = choose(dd, j.full, routed, j)
                routed += 1
                d = dd[j.target]
                d.wait.append(j)
                d.jobs.add(j.id)
                emit('T', j.id, j.target)
        for d in dd:
            while d.wait:
                j = d.wait[0]
                keys = matches(d, j)
                avail = d.pages-physical(d)+sum(map(len, d.idle.values()))
                if j.full-sum(bool(d.shared[k]) for k in keys) > avail:
                    break
                d.wait.popleft()
                d.claims[j.id] = j
                j.reserve = now
                j.hits = len(keys)
                for k in keys:
                    d.shared[k].add(j.id)
                    d.idle.pop(k, None)
                while physical(d) > d.pages:
                    _, group = d.idle.popitem(last=False)
                    for k in group:
                        del d.shared[k]
                s = pp[j.src]
                s.held[j.id].difference_update(range(j.hits))
                j.payload = j.pages-j.hits
                if j.payload and channels > 1:
                    pending.append(j)
                elif j.payload:
                    j.start = max(now, tail)
                    tail = j.start+config['setup_ns']
                    for offset in range(j.hits, j.pages):
                        tail += config['page_ns']
                        dma.append((tail, j, offset))
                    j.ready = tail
                else:
                    j.start = j.ready = now
                    del s.held[j.id]
                    s.jobs.remove(j.id)
                emit('R', j.id, j.hits, j.start, j.ready)
                if not j.payload:
                    commit(j)
        while pending and len(active) < channels:
            j = pending.popleft()
            j.start = now
            j.left = Fraction(config['setup_ns'] + config['page_ns'])
            j.offset = j.hits
            active.append(j)
            emit('L', j.id)
        while requests and requests[0].send == now:
            j = requests.popleft()
            j.src = choose(pp, j.pages, j.id)
            pp[j.src].wait.append(j)
            pp[j.src].jobs.add(j.id)
            emit('A', j.id, j.src)
        for i, s in enumerate(pp):
            if s.end is not None:
                continue
            q, cost = s.budget, s.launch_ns
            for k in range(s.batch):
                if not q:
                    break
                if len(s.running) == k:
                    if not s.wait or sum(map(len, s.held.values()))+s.wait[0].pages > s.pages:
                        break
                    j = s.wait.popleft()
                    j.admit = now
                    s.held[j.id] = set(range(j.pages))
                    s.running.append(j)
                j = s.running[k]
                grant = min(s.chunk, q, j.p-j.cursor)
                for _ in range(grant):
                    j.cursor += 1
                    q -= 1
                    cost += s.token_ns+j.cursor
                emit('G', j.id, grant, j.cursor)
            if s.running:
                s.end = now+cost
                emit('P', i, s.end)
        for d in dd:
            assert physical(d) <= d.pages
            if d.end is not None:
                continue
            while d.ready and len(d.running) < d.batch:
                j = d.ready.popleft()
                j.decode = now
                emit('D', j.id)
                d.running.append(j)
            if d.running:
                d.end = now+d.launch_ns+sum(d.token_ns+j.p+j.o-j.remaining for j in d.running)
    return events, result


def cases():
    path = ROOT/'examples'/'pd17'
    example = json.loads((path/'system.json').read_text())
    with (path/'trace.csv').open() as f:
        data = [(int(r['arrival_ns']), int(r['input_length']), int(r['output_length']),
                 tuple(map(int, r['prefix'].split()))) for r in csv.DictReader(f)]
    yield example, data
    yield dict(example, channels=3), data
    yield json.loads((path/'parallel.json').read_text()), [(0,64,2,()), (0,48,2,()), (0,48,2,())]
    # A 4-page source starts a second prompt on the first of four completions.
    base = dict(prefill=[dict(pages=4, batch=2, budget=64, chunk=64, launch_ns=0, token_ns=0)],
                decode=[dict(pages=10, batch=3, launch_ns=0, token_ns=0)],
                route='least', setup_ns=0, page_ns=2000, release='page', reuse=False)
    yield base, [(0, 64, 5, ()), (0, 16, 8, ()), (4080, 1, 1, ())]
    yield dict(base,release='command'), [(0, 64, 5, ()), (0, 16, 8, ())]
    yield base, [(2**63-2, 1, 1, ())]
    overlap = dict(base, channels=16, page_ns=1, prefill=[dict(base['prefill'][0], pages=16, batch=8,
                                                             budget=512)])
    yield overlap, [(0, 32, 3, ())]*16
    # The service coordinate exceeds 2^63, but every visible time fits.
    yield dict(overlap, page_ns=10**9, prefill=[dict(base['prefill'][0], pages=32768, chunk=65536,
                                                    budget=65536)],
               decode=[dict(base['decode'][0], pages=32768)]), [(0, 524286, 2, ())]
    rng = random.Random(17037)
    for i in range(48):
        def worker():
            return dict(pages=rng.randint(2, 13), batch=rng.randint(1, 5),
                        launch_ns=rng.randrange(10), token_ns=rng.randrange(10))

        pp = [dict(**worker(), budget=rng.randint(8, 96), chunk=rng.randint(4, 48))
              for _ in range(1 + i % 3)]
        dd = [worker() for _ in range(1 + (i//3) % 4)]
        pp[-1]['pages'], dd[-1]['pages'] = 7, 8
        system = dict(prefill=pp, decode=dd, setup_ns=rng.randrange(6), page_ns=rng.randint(1, 500),
                      route=('least', 'rr', 'cache')[(i//2) % 3], release='page',
                      reuse=i % 4 != 0 or (i//2) % 3 == 2)
        data, t = [], 0
        for _ in range(45):
            p = rng.choice([1, 16, 31, 32, 48, 54, 63, 77, 80])
            labels = rng.choice([(1, 3, 4, 5), (1, 3, 6, 7), (2, 3, 4, 5), ()])[:p//16]
            t += rng.choice([0, 0, 1, 10, 100, 3000])
            data.append((t, p, rng.choice([1, 2, 3, 4, 6, 17, 29, 45]), labels))
        yield system, data
        if i%8==0:
            yield dict(system,release='command'), data
        yield dict(system, channels=(2,3,5,8,16)[i%5], release='command' if i%8==1 else 'page'), data


def check(work):
    aggregate = Counter()
    for i, (system, data) in enumerate(cases()):
        expected, result = oracle(system, data)
        pd.configure(system, work/'config')
        with (work/'input.csv').open('w') as f:
            print('arrival_ns,input_length,output_length,prefix', file=f)
            for t, p, d, keys in data:
                print(t, p, d, ' '.join(map(str, keys)), file=f, sep=',')
        pd.serialize(work/'input.csv', work/'input.txt')
        aggregate.update(cases=1, requests=len(data), events=len(expected))
        modes = [('page',), ('step',), ('span',), ('heap',)]
        if system.get('channels', 1) > 1:
            modes += [('span','page'), ('span','bisect'), ('span','bound')]
        for mode, *args in modes:
            cmd = [BINARY, 'input.txt', 'config', mode, 'requests.csv', 'events']
            stats = json.loads(subprocess.check_output(cmd+args, cwd=work))
            actual = (work/'events').read_text().splitlines()
            if actual != expected:
                j = next((j for j, (x, y) in enumerate(zip(expected, actual)) if x != y),
                         min(len(expected), len(actual)))
                raise AssertionError((i, mode, j, expected[j:j+3], actual[j:j+3]))
            with (work/'requests.csv').open() as f:
                rows = csv.reader(f)
                next(rows)
                assert [list(map(int, r)) for r in rows] == result, (i, mode)
            assert stats['done'] == len(data)
            assert stats['link']['pages'] == sum(r[-1] for r in result)
            for col, name in ((5, 'p90_ttft_ns'), (10, 'p90_e2e_ns')):
                assert stats[name] == sorted(r[col]-r[3] for r in result)[(9*len(data)-1)//10]
            if mode == 'heap':
                aggregate.update(reuse_pages=stats['reuse_pages'], blocked=stats['delayed_reservations'],
                                 duplicate_pages=sum(d['duplicate_pages'] for d in stats['decode']),
                                 evicted_pages=sum(d['evicted_pages'] for d in stats['decode']),
                                 source_wakes=stats['source_wakes'],
                                 multi_queries=stats['link']['multi_queries'])
        if i < 3:
            pd.routes(work/'requests.csv', work/'config.routes')
            pd.configure(dict(system, route='fixed'), work/'config')
            subprocess.check_output([BINARY, 'input.txt', 'config', 'span', '-', 'events'], cwd=work)
            assert (work/'events').read_text().splitlines() == expected
    print(json.dumps(aggregate))


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as temp:
        check(Path(temp))
