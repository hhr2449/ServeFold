"""Bound round-start population by an inductive interval at each service state."""
import argparse
from collections import deque
import json
from orbit import decide


def bound(job, limit=3000, witness=3000):
    if limit < 1 or witness < 0:
        raise ValueError("positive expansion limit and nonnegative witness limit required")
    params = {k:v for k,v in job.items() if k not in ("probe","sparse","enclose","limit")}
    initial = (len(job["burst"]),0,(),())

    def step(key, age):
        return decide(**params, _point=(key,age))

    # Fixed population below saturation, single affine edge above it.
    spans = {initial:(0,0)}
    queue = deque([initial])
    pending = {initial}
    visits = 0
    upper = 0
    while queue:
        if visits == limit:
            return dict(result="unresolved",visits=visits,keys=len(spans)), None
        src = queue.popleft()
        pending.remove(src)
        visits += 1
        lo, hi = spans[src]
        while lo <= hi:
            dst, a, n, right, _ = step(src,lo)
            end = min(right,hi) if right is not None else hi
            # Idle resets to the next arrival, independent of the current age.
            b = a+(end-lo) if n else a
            if right is None and end > lo:
                n = step(src,end)[2]
            upper = max(upper,n)
            if dst in spans:
                old_lo, old_hi = spans[dst]
                a, b = min(a,old_lo), max(b,old_hi)
            if spans.get(dst) != (a,b):
                spans[dst] = a,b
                if dst not in pending:
                    queue.append(dst)
                    pending.add(dst)
            lo = end+1

    result = dict(result="bounded",visits=visits,keys=len(spans),upper=upper)
    key, age = initial, 0
    elapsed = rounds = lower = 0
    while rounds < witness:
        dst, y, n, _, cost = step(key,age)
        lower = max(lower,n)
        if n == upper:
            result.update(peak=upper,round=rounds+1,time_ns=elapsed)
            break
        key, age = dst, y
        elapsed += cost
        rounds += n > 0
    result["lower"] = lower
    return result, spans


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job",type=argparse.FileType())
    parser.add_argument("--limit",type=int,default=3000)
    parser.add_argument("--witness",type=int,default=3000)
    parser.add_argument("--certificate",type=argparse.FileType("w"))
    args = parser.parse_args()
    response, table = bound(json.load(args.job),args.limit,args.witness)
    if table and args.certificate:
        for key,(lo,hi) in table.items():
            print(json.dumps([key,lo,hi]),file=args.certificate)
    print(json.dumps(response))
