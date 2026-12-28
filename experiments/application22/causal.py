"""Reconcile a single-action study by request identity, including feedback reordering."""
import csv
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

# Dual deadline uses 250ms TTFT and 5s E2E, scaled together.
DUE = 5_000_000_000
PHASE = ('first', 'finish', 'dispatch', 'admit')


def table(path):
    with path.open(newline='') as f:
        yield from csv.DictReader(f)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def by_id(path):
    result = {}
    for row in table(path):
        i = int(row['id'])
        if i in result or int(row.get('attempt', 0)):
            raise ValueError(f'{path}: expected unique request, attempt=0')
        result[i] = row
    return result


def world(path, keys):
    req = by_id(path / 'requests.csv')
    actions = by_id(path / 'decisions.csv')
    if req.keys() != keys or actions.keys() != keys:
        raise ValueError('identity sets differ')
    for k, v in req.items():
        if (v['send'], v['instance']) != (actions[k]['send_ns'], actions[k]['actual_instance']):
            raise ValueError('request and dispatch differ')
        t = [int(v[name]) for name in ('send', 'admit', 'first', 'finish')]
        if t != sorted(t):
            raise ValueError('inverted request phases')
    observations = {}
    for j, row in enumerate(table(path / 'events.csv')):
        i, kind = int(row['id']), row['kind']
        record = (int(row['time_ns']), int(row['resource_id']))
        expected = req[i]['send' if kind == 'dispatch' else kind]
        if record != (int(expected), int(req[i]['instance'])) or (i, kind) in observations or int(row['event_id']) != j:
            raise ValueError('event disagrees with request')
        observations[i, kind] = record
    if len(observations) != len(PHASE) * len(keys):
        raise ValueError('expected four events per request')
    return req, actions, observations


def threshold(r):
    return max(20 * (int(r['first']) - int(r['send'])), int(r['finish']) - int(r['send']))


def sweep(a, b):
    changes = Counter()
    for i in a:
        changes[threshold(b[i])] += 1
        changes[threshold(a[i])] -= 1
    # Exact [left, right) sets. Equal-time arrivals enter together.
    balance = 0
    left = 0
    result = []
    for t, diff in sorted(changes.items()):
        if diff:
            if left < t:
                result.append((left, t, balance))
            left, balance = t, balance + diff
    if balance:
        raise ValueError('unbalanced coverage')
    result.append((left, None, 0))
    return result


def audit(name, root, ids, csv_out):
    names = {i: v['external_id'] for i, v in by_id(ids).items()}
    if len(set(names.values())) != len(names):
        raise ValueError('ambiguous business identity')
    ref = root / 'cells/kv'
    alt = root / 'control/alternate'
    same = root / 'control/same'
    for file in ('requests.csv', 'events.csv'):
        if sha(ref / file) != sha(same / file):
            raise ValueError('forcing original differs')
    a, p, before = world(ref, names.keys())
    b, q, after = world(alt, names.keys())
    cut = json.loads((root / 'control/alternate-diff/comparison.json').read_bytes())['intervention']
    if not cut['verified']:
        raise ValueError('unverified intervention')
    target = cut['id']
    if [k for k, x in q.items() if x['action'] == 'override'] != [target]:
        raise ValueError('not one override')
    if p[target]['proposed_instance'] != q[target]['proposed_instance'] or p[target]['actual_instance'] == q[target]['actual_instance']:
        raise ValueError('target proposal or replacement disagrees')
    for k, x in p.items():
        if int(x['dispatch_id']) < cut['dispatch_id'] and q[k] != x:
            raise ValueError('changed pre-cut action')
    changes = {k: sum(p[i][k] != q[i][k] for i in names) for k in ('send_ns', 'dispatch_id', 'proposed_instance')}
    for k, field in zip(changes, ('send_changes', 'order_changes', 'later_proposals_changed')):
        if changes[k] != cut[field]:
            raise ValueError('keyed action count differs')
    def first(key):
        i = min((i for i in names if p[i][key] != q[i][key]),
                key=lambda i: int(p[i]['dispatch_id']), default=None)
        return None if i is None else dict(id=i, external=names[i], before=p[i], after=q[i])
    def event(predicate):
        keys = ((i, k) for (i, k), x in before.items() if x != after[i, k] and predicate(i, k))
        item = min(keys, key=lambda z: (min(before[z][0], after[z][0]), PHASE.index(z[1]), z[0]), default=None)
        if not item:
            return None
        i, k = item
        if min(before[item][0], after[item][0]) < cut['send_ns']:
            raise ValueError('earlier event changed')
        return dict(id=i, external=names[i], kind=k, before_ns_worker=before[item], after_ns_worker=after[item])
    winners = [names[i] for i in names if threshold(b[i]) <= DUE < threshold(a[i])]
    losers = [names[i] for i in names if threshold(a[i]) <= DUE < threshold(b[i])]
    delta = {k: sum(int(b[i][k]) - int(a[i][k]) for i in names) for k in ('computed', 'hit', 'preempt', 'send', 'finish')}
    intervals = sweep(a, b)
    for l, r, count in intervals:
        csv_out.writerow([name, l, r, count])
    fixed = next(z for z in intervals if z[0] <= DUE and (z[1] is None or DUE < z[1]))
    if fixed[2] != len(winners) - len(losers):
        raise ValueError('fixed threshold inconsistent')
    def closest(sign):
        return min((z for z in intervals if sign*z[2] > 0),
                   key=lambda z: max(0, z[0]-DUE, DUE-z[1]+1), default=None)
    return dict(n=len(names), cut=[target, names[target]], changes=changes,
                first_proposal=first('proposed_instance'), first_send=first('send_ns'),
                first_non_dispatch=event(lambda i, k: k != 'dispatch'),
                first_other_inflight=event(lambda i, k: k != 'dispatch' and i != target and
                    int(p[i]['dispatch_id']) < cut['dispatch_id'] and int(a[i]['finish']) > cut['send_ns']),
                first_other_work=event(lambda i, k: i != target and k in ('admit','first','finish')
                    and (a[i]['hit'], a[i]['computed']) != (b[i]['hit'], b[i]['computed'])),
                delta=delta, fixed=fixed, recovered=winners, new_miss=losers,
                nearest_positive=closest(1), nearest_negative=closest(-1))


def main(qwen, agent, agent_input, out):
    cases = [(str(s), qwen / str(s) / 'm4', qwen / str(s) / 'input/ids.csv') for s in (0, 20736, 120000)]
    cases.append(('agent', agent, agent_input / 'ids.csv'))
    out.mkdir(parents=True, exist_ok=True)
    result = {}
    with (out / 'intervals.csv').open('w', newline='') as f:
        w = csv.writer(f)
        w.writerow(('window', 'inclusive_e2e_ns', 'exclusive_e2e_ns', 'net_good'))
        for name, root, ids in cases:
            r = result[name] = audit(name, root, ids, w)
            print(name, r['changes'], r['delta'], r['fixed'], r['nearest_positive'], r['first_other_inflight'])
    (out / 'identity.json').write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    main(*map(Path, sys.argv[1:]))
