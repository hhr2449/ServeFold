"""Minimum deployment portfolios for completed ServeFold.capacity24/1 receipts."""
import argparse
import hashlib
import json
from fractions import Fraction
from heapq import heappush, heapreplace
from math import inf
from pathlib import Path


def frontier(people, k):
    """Pareto minimal positive integer deadline pairs allowing k joint successes."""
    delays = []
    for row in people.values():
        x, y = row["first"] - row["arrival"], row["end"] - row["arrival"]
        if not 0 <= x <= y:
            raise ValueError("require arrival <= first <= end")
        delays.append((max(1, x), max(1, y)))
    curve, heap = [], []
    for x, y in sorted(delays):
        if len(heap) < k:
            heappush(heap, -y)
        elif y < -heap[0]:
            heapreplace(heap, -y)
        if len(heap) == k and (not curve or -heap[0] < curve[-1][1]):
            if curve and x == curve[-1][0]:
                curve.pop()
            curve.append((x, -heap[0]))
    return curve


def factor(curve, t, l):
    """Least common multiplier, floored at one. x/t rises while y/l falls."""
    lo, hi = 0, len(curve)
    while lo < hi:
        mid = (lo + hi) // 2
        x, y = curve[mid]
        if x*l < y*t:
            lo = mid + 1
        else:
            hi = mid
    return max(Fraction(1), min(max(Fraction(x, t), Fraction(y, l))
                               for x, y in curve[max(0, lo-1):lo+1]))


def requirements(curves, costs, slo, lower):
    """Yield nondominated budgets and deadlines, or only the input SLO."""
    if slo:
        t, l = slo["ttft_ns"], slo["e2e_ns"]
        best = min((b for b, curve in zip(costs, curves)
                    if any(x <= t and y <= l for x, y in curve)), default=None)
        if best is not None:
            yield best, t, l
        return
    best = {}
    for t, l, b in sorted((max(x, lower[0]), max(y, lower[1]), b)
                           for b, curve in zip(costs, curves) for x, y in curve):
        if any(old <= b and end <= l for old, end in best.items()):
            continue
        best[b] = l
        yield b, t, l


def record(bounds, point, curves, costs):
    budget, t, l = point[1:]
    ratios = sorted((factor(curve, t, l), i)
                    for i, curve in enumerate(curves) if costs[i] <= budget)
    # If all cheaper alternatives are absent, this query forces at least the next ratio.
    missing = 0
    for ratio, i in ratios + [(inf, None)]:
        if ratio > bounds[missing][0]:
            bounds[missing] = (ratio, point)
        if i is not None:
            missing |= 1 << i


def summarize(names, bounds, subset, points):
    full = len(bounds) - 1
    for i in range(len(names)):
        bit = 1 << i
        for m in range(len(bounds)):
            if m & bit and bounds[m ^ bit][0] > bounds[m][0]:
                bounds[m] = bounds[m ^ bit]

    def describe(keep):
        q, witness = bounds[full ^ keep]
        result = dict(keep=[name for i, name in enumerate(names) if keep >> i & 1],
                      possible=q != inf, binding=witness)
        if q != inf:
            q = max(q, Fraction(1))
            result.update(multiplier=[q.numerator, q.denominator], extra_percent=float(100*(q-1)))
        return result

    opt = {}
    for keep in range(full+1):
        size = keep.bit_count()
        if size not in opt or bounds[full ^ keep][0] < bounds[full ^ opt[size]][0]:
            opt[size] = keep
    result = dict(requirements=points, minimum_exact=min(s for s, m in opt.items()
                  if bounds[full ^ m][0] <= 1), by_size=[describe(m) for m in opt.values()],
                  without={n: describe(full ^ (1 << i)) for i, n in enumerate(names)})
    if subset:
        mask = 0
        for name in subset:
            mask |= 1 << names.index(name)
        result["subset"] = describe(mask)
    return result


def solve(paths, subset=(), lower=(1, 1)):
    if min(lower) < 1:
        raise ValueError("deadline floors must be positive integer nanoseconds")
    inputs, reference = [], None
    counts = [0, 0]
    for path in paths:
        doc = json.loads(Path(path).read_bytes())
        if doc["schema"] != "ServeFold.capacity24/1":
            raise ValueError("expected ServeFold.capacity24/1")
        if "receipt_sha256" in doc:
            expected = doc.pop("receipt_sha256")
            payload = json.dumps(doc, separators=(",", ":"), sort_keys=True).encode()
            if hashlib.sha256(payload).hexdigest() != expected:
                raise ValueError(f"{path}: receipt contents changed")
        grid = doc["candidates"]
        signature = (grid, doc["protocol_sha256"], doc["runtime"], doc["slo"], doc["percent"])
        if reference is None:
            reference = signature
            names = list(grid)
            if not 1 <= len(names) <= 12 or not 1 <= doc["percent"] <= 100:
                raise ValueError("require 1..12 actions and percent in 1..100")
            costs = [sum(grid[n][:2]) for n in names]
            tables = [[(0, None)] * (1 << len(names)) for _ in range(2)]
        elif signature != reference:
            raise ValueError("mixed protocol, actions, target or runtime")
        ids, curves = None, []
        for name in names:
            arm = doc["arms"].get(name + "-live")
            if not arm or any(arm[key] != doc["runtime"][key] for key in ("version", "build")):
                raise ValueError(f"{path}: require every live arm from one build, check {name}")
            people = arm["people"]
            # The clock, arm identity and original head count must agree.
            # Derive all deadline decisions from raw timings below.
            meta = doc["scores"][name + "-live"]
            if (meta["clock"], meta["name"], meta["n"]) != ("live", name, len(people)):
                raise ValueError(f"{path}: inconsistent live arm identity or user count for {name}")
            p, d, _ = grid[name]
            if arm["files"]["config.json"] != arm["config_sha256"] or any(
                    not (-1 <= row["p"] < p and -1 <= row["d"] < d) for row in people.values()):
                raise ValueError(f"{path}: inconsistent config or worker outside deployment for {name}")
            if ids is None:
                ids = people.keys()
                k = (len(ids) * doc["percent"] + 99) // 100
            if not people or ids != people.keys() or any(p["result"] != "success" for p in people.values()):
                raise ValueError(f"{path}: require identical nonempty IDs and successful results")
            curves.append(frontier(people, k))
        inputs.append(dict(requests_sha256=doc["requests_sha256"], n=len(ids), need=k))
        for j, slo in enumerate((doc["slo"], None)):
            for b, t, l in requirements(curves, costs, slo, lower):
                record(tables[j], (len(inputs)-1, b, t, l), curves, costs)
                counts[j] += 1
    return dict(schema="ServeFold.cover24/1", inputs=inputs, candidates=names, replicas=costs,
                runtime=reference[2], protocol_sha256=reference[1], slo=reference[3], percent=reference[4],
                binding_fields=["input_index", "max_replicas", "ttft_ns", "e2e_ns"],
                lower_ns=dict(ttft=lower[0], e2e=lower[1]),
                fixed=summarize(names, tables[0], subset, counts[0]),
                all_limits=summarize(names, tables[1], subset, counts[1]))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("receipts", nargs="+")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--subset", help="comma-separated deployment names")
    ap.add_argument("--min-ttft-ns", type=int, default=1, help="restrict all_limits to TTFT deadlines >= this")
    ap.add_argument("--min-e2e-ns", type=int, default=1, help="restrict all_limits to E2E deadlines >= this")
    args = ap.parse_args()
    try:
        result = solve(args.receipts, args.subset.split(",") if args.subset else (),
                       (args.min_ttft_ns, args.min_e2e_ns))
    except (KeyError, ValueError) as exc:
        ap.error(str(exc))
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")
    print("Minimum exact counts: fixed", result["fixed"]["minimum_exact"],
          "all limits", result["all_limits"]["minimum_exact"])


if __name__ == "__main__":
    main()
