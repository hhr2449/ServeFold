"""Exact worst-case p90 selection from one or more kv-prices surfaces."""
import csv
import json
from fractions import Fraction
from math import inf
from pathlib import Path

from workload import integer_ns

START = (Fraction(0), 0)
END = (inf, 0)


def arguments(sub):
    p = sub.add_parser('certify', help='find a KV price band satisfying all windows')
    p.add_argument('surfaces', nargs='+', type=Path, help='kv-prices surface.csv files')
    p.add_argument('--ttft-ms', required=True)
    p.add_argument('--e2e-ms', required=True)
    p.add_argument('--tolerance', required=True, help='relative radius such as 0.05')
    p.add_argument('--instances', type=int, help='restrict the result to this fleet size')
    p.add_argument('--price', help='check this exact center at --instances, e.g. 5/2048')


def cut(c):
    p, q, side = c
    if q < 0 or p < 0 or side not in (0, 1):
        raise ValueError('invalid nonnegative price cut')
    return (Fraction(p, q), side) if q else END


def encode(c):
    x, side = c
    return [1, 0, 0] if x == inf else [x.numerator, x.denominator, side]


def inside(lo, hi):
    x, side = lo
    if not side:
        return x
    return x + 1 if hi == END else (x + hi[0])/2


def load(path):
    # Rows used at exactly m and rows usable forever starting at m+1.
    tight, spare = {}, {}
    with path.open(newline='') as src:
        for row in csv.DictReader(src):
            m = int(row['actors_used'])
            lo, hi = map(cut, json.loads(row['tight']))
            extra, stop = map(cut, json.loads(row['spare']))
            if m < 1 or lo >= hi or extra < lo or stop != hi:
                raise ValueError(f'{path} has inconsistent price bounds')
            item = (int(row['p90_ttft_ns']), int(row['p90_e2e_ns']), int(row['ordinal']))
            tight.setdefault(m, []).append((lo, hi, item))
            if extra < hi:
                spare.setdefault(m+1, []).append((extra, hi, item))
    if not tight or len(tight) != max(tight):
        raise ValueError(f'{path} has missing fleet sizes')
    return tight, spare


def select(paths, first, end, radius, instances=None, price=None):
    if not 0 <= radius < 1:
        raise ValueError('relative tolerance must be in [0,1)')
    if instances is not None and instances < 1:
        raise ValueError('instances must be positive')
    if price is not None and (instances is None or price < 0):
        raise ValueError('a nonnegative price requires --instances')
    tables = [load(p) for p in paths]
    limit = max(len(t) for t, _ in tables)
    stable = [[] for _ in paths]
    lower, upper = 1-radius, 1+radius
    result = dict(tolerance=str(radius), windows=len(paths), instances=instances,
                  ttft_ns=first, e2e_ns=end, decision='infeasible')
    # Validate the complete partition, including the stationary tail.
    chosen = False
    for m in range(1, limit+2):
        bad = []
        check = not chosen and (instances is None or m == min(instances, limit+1))
        for i, (tight, spare) in enumerate(tables):
            stable[i].extend(spare.get(m, []))
            prev = START
            for lo, hi, (x, y, ordinal) in sorted(stable[i]+tight.get(m, [])):
                if lo != prev:
                    raise ValueError(f'{paths[i]} has a gap or overlap at {m} workers')
                prev = hi
                if not check or (x <= first and y <= end):
                    continue
                # Eliminate centers whose uncertainty band intersects this failure.
                a = (lo[0]/upper, lo[1])
                b = (hi[0]/lower, hi[1])
                bad.append((a, b))
                if price is not None and a <= (price, 0) < b and 'violation' not in result:
                    l = max(lo, (price*lower, 0))
                    h = min(hi, (price*upper, 1))
                    result['violation'] = dict(window=i+1, ordinal=ordinal,
                        actual_price=str(inside(l, h)), p90_ttft_ns=x, p90_e2e_ns=y)
            if prev != END:
                raise ValueError(f'{paths[i]} has no tail at {m} workers')
        if not check:
            continue
        feasible = []
        pos = START
        for a, b in sorted(bad):
            if pos < a:
                feasible.append((pos, a))
            pos = max(pos, b)
        if pos < END:
            feasible.append((pos, END))
        if price is not None:
            result.update(price=str(price), decision='fail' if 'violation' in result else 'pass')
        if feasible:
            chosen = True
            result['intervals'] = [[encode(l), encode(h)] for l, h in feasible]
            if price is None:
                result.update(instances=instances or m, decision='feasible',
                              price=str(inside(*feasible[0])))
    return result


def run(a):
    try:
        radius = Fraction(a.tolerance)
        price = Fraction(a.price) if a.price is not None else None
    except ZeroDivisionError as exc:
        raise ValueError('zero denominator in tolerance or price') from exc
    return select(a.surfaces, integer_ns(a.ttft_ms, 6), integer_ns(a.e2e_ms, 6),
                  radius, a.instances, price)
