"""Re-score two captured closed candidate menus from complete request clocks."""
import argparse
from bisect import bisect_right
import json
from pathlib import Path

SECOND = 10**9
COLUMNS = ['id', 'send', 'admit', 'first', 'finish', 'hit', 'preempt', 'worker']


def score(rows, target, rps):
    ttft = sorted(r[3] - r[1] for r in rows)
    duration = max(r[4] for r in rows)
    count = len(rows)
    k = (duration * rps + SECOND - 1) // SECOND
    good = bisect_right(ttft, target)
    mean_gate = (sum(ttft) + count - 1) // count
    rate_gate = ttft[k-1] if k <= count else None
    return dict(count=count, good=good, required=k, duration_ns=duration,
                sum_ttft_ns=sum(ttft), mean_gate_ns=mean_gate, rate_gate_ns=rate_gate,
                gate_ns=max(mean_gate, rate_gate) if rate_gate is not None else None,
                feasible=good >= k and target >= mean_gate)


def decision(menu, cells, limit):
    active = [name for name, s in cells.items()
              if s['gate_ns'] is not None and s['gate_ns'] <= limit]
    best = min((menu[n] for n in active), default=None)
    missing = [n for n in menu if n not in cells]
    unknown = [n for n in missing if best is None or menu[n] < best]
    return dict(best_observed_gpus=best, certified=not unknown, unresolved=unknown,
                tied_observed=[n for n in active if menu[n] == best], not_run=missing)


def audit(data, target):
    if data['schema'] != 'ServeFold.clockgap/1' or len(data['runs']) != 2:
        raise ValueError('need two runs in ServeFold.clockgap/1')
    menu = data['gpus']
    rate = data['min_goodput_rps']
    if not menu or type(rate) is not int or rate < 1 or target < 0 or any(
            type(g) is not int or g < 1 for g in menu.values()):
        raise ValueError('invalid menu, rate or threshold')
    arms = {}
    indexed = {}
    population = None
    breaks = {0}
    for arm, cells in data['runs'].items():
        if not cells or not cells.keys() <= menu.keys():
            raise ValueError('empty run or unknown configuration')
        metrics, table = {}, {}
        for name, rows in cells.items():
            ids = {}
            for row in rows:
                i, send, admit, first, end, hit, preempt, worker = row
                if (not isinstance(i, str) or not i or i in ids or
                        any(type(t) is not int for t in row[1:]) or
                        not (0 <= send <= admit <= first <= end) or
                        min(hit, preempt, worker) < 0):
                    raise ValueError(f'invalid clock or duplicate identity in {arm}/{name}')
                ids[i] = row
            arrivals = {i: r[1] for i, r in ids.items()}
            if not ids or min(arrivals.values()) != 0 or max(r[4] for r in rows) <= 0:
                raise ValueError('require origin at zero and positive drain time')
            if population is None:
                population = arrivals
            if arrivals != population:
                raise ValueError(f'{arm}/{name}: request identity or arrival mismatch')
            table[name] = ids
            metrics[name] = score(rows, target, rate)
            gate = metrics[name]['gate_ns']
            if gate is not None:
                breaks.add(gate)
        arms[arm] = dict(evaluated=list(cells), cells=metrics, **decision(menu, metrics, target))
        indexed[arm] = table

    left, right = indexed.values()
    order = sorted(population, key=lambda i: (population[i], i))
    differences = {}
    for name in menu:
        if name not in left or name not in right:
            continue
        changed = []
        flips = [[], []]
        for i in order:
            x, y = left[name][i], right[name][i]
            if x != y:
                changed.append(i)
            a, b = x[3] - x[1] <= target, y[3] - y[1] <= target
            if a != b:
                flips[int(b)].append(i)
        first = None
        if changed:
            i = changed[0]
            first = dict(id=i, left=left[name][i], right=right[name][i])
        differences[name] = dict(changed=len(changed), first_changed_request=first,
                                 only_left_good=flips[0], only_right_good=flips[1])
    # Only claim different minima when unobserved cells cannot lower either minimum.
    intervals = []
    edges = sorted(breaks)
    for lo, stop in zip(edges, edges[1:] + [None]):
        picks = [decision(menu, a['cells'], lo) for a in arms.values()]
        cards = [p['best_observed_gpus'] for p in picks]
        if (not all(p['certified'] for p in picks) or None in cards or cards[0] == cards[1]):
            continue
        hi = stop - 1 if stop is not None else None
        if intervals and intervals[-1]['hi_ns'] == lo - 1 and intervals[-1]['gpus'] == cards:
            intervals[-1]['hi_ns'] = hi
        else:
            intervals.append(dict(lo_ns=lo, hi_ns=hi, gpus=cards))
    return dict(kind='rescore', ttft_ns=target, min_goodput_rps=rate, columns=COLUMNS,
                arm_order=list(arms), arms=arms, paired=differences, different_minima=intervals)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('path', type=Path)
    p.add_argument('--ttft-ns', type=int, required=True)
    args = p.parse_args()
    print(json.dumps(audit(json.loads(args.path.read_bytes()), args.ttft_ns), indent=2))


if __name__ == '__main__':
    main()
