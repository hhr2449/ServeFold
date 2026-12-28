"""Exact periodic FCFS stability for finite private workloads. See README.md."""
import argparse
from bisect import bisect_right
import json


def enclosure(paths, age):
    """Find a connected invariant in the union of observed return intervals."""
    left = min(a for a, b, d in paths)
    # Unbounded positive returns are handled by the divergence test.
    right = max([age] + [b+max(0,d) for a,b,d in paths if b is not None])
    while True:
        # A positive branch crossing the right bound cannot be kept at
        # a smaller right boundary within that branch. Likewise on the left.
        sources = {}
        for a,b,d in paths:
            lo, hi = max(a,left), min(b,right) if b is not None else right
            if lo <= hi and left <= lo+d and hi+d <= right:
                sources[lo,hi,d] = paths[a,b,d]
        intervals = []
        for lo,hi,d in sorted(sources):
            if intervals and lo <= intervals[-1][1]+1:
                intervals[-1][1] = max(intervals[-1][1],hi)
            else:
                intervals.append([lo,hi])
        component = next((x for x in intervals if x[0] <= age <= x[1]), None)
        if not component:
            return None
        if component == [left,right]:
            return dict(interval=component,returns=[dict(lo=lo,hi=hi,drift_ns=d,
                        **segment) for (lo,hi,d),segment in sources.items()])
        left,right = component


def decide(period, arrivals, burst, pages, batch, budget, fair, clock="stages",
           reserve=False, page_size=16, limit=0, sparse=False, probe=False, enclose=False, trace=None, jumps=None,
           ledger=None, _point=None):
    offsets = [t for t, p, d in arrivals]
    if not (offsets and 0 < offsets[0] <= offsets[-1] <= period and offsets == sorted(offsets)
            and 1 <= batch <= 2048 and batch <= budget <= 65536 and 1 <= fair <= 65536
            and page_size in (8, 16, 32, 64) and clock in ("position", "stages")
            and all(p > 0 and d > 0 and p+d-1 <= pages*page_size
                    for p, d in [*burst, *((p, d) for t, p, d in arrivals)])):
        raise ValueError("invalid workload, policy, or insufficient space for a single request")
    def size(x):
        return (x+page_size-1)//page_size

    r = len(offsets)
    cut = max(2, budget//(fair+1)+1)
    live = []       # (id, prompt, target, computed, outputs)
    retry = []      # (id, prompt, target, outputs, full pages, FIFO right endpoint)
    fresh = now = done = preempt = hits = peak = steps = 0
    free = pages
    recent, low, resets = {}, {}, {}
    guards = []
    examined = 0
    last_fresh = -1
    if enclose and ledger is not None:
        raise ValueError('enclose is for infinite stability only')
    returns = {}
    def arrival(i):
        cycle, pos = divmod(i, r)
        return cycle*period+offsets[pos]
    if _point is not None:
        # One projected transition for bounds.py. IDs have no effect on
        # service in this model. Origin is the current input epoch.
        (z,h,active,stack), now = _point
        live = [(i,*row) for i,row in enumerate(active)]
        retry = [(len(live)+i,*row) for i,row in enumerate(stack)]
        fresh = len(burst)-z+h
        free -= sum(size(c) for p,d,c,out in active)
    while True:
        j = max(0, fresh-len(burst))
        epoch, head = divmod(j, r)
        prefix = max(0, len(burst)-fresh)
        age = now-epoch*period
        q, rem = divmod(age, period)
        waiting = prefix+q*r+bisect_right(offsets, rem)-head
        if ledger is not None:
            if done == ledger.n:
                return ledger.finish(steps, examined, now, preempt, hits)
            waiting = min(waiting, ledger.n-fresh)
        busy = len(live)+len(retry)
        if not (busy+waiting):
            recent.clear()
            guards.clear()
            now += offsets[head]-age
            if _point is not None:
                return _point[0], now, 0, now-1, now-age
            continue
        n = busy+waiting
        peak = max(peak, n)
        saturated = n >= max(cut, batch)
        # In a long saturated run, memoize only at changes of the fresh
        # cursor. Keep all guards, intersecting those between samples.
        sample = not sparse or not (saturated and guards and fresh == last_fresh)
        last_fresh = fresh
        key = None
        if sample:
            key = (prefix, head, tuple(x[1:] for x in live), tuple(x[1:] for x in retry))
        if sample and ledger is not None:
            # Before the last burst member departs and inside the finite
            # drain, enforce detailed service with a nonrepeating key.
            if (ledger.n-fresh < max(cut, batch) or prefix or
                    any(i < len(burst) for i in ledger.pending)):
                key += (steps,)
            else:
                key += (ledger.state(live, retry, fresh, now),)
        point = (age, steps, now, done, preempt, hits, len(guards))
        # In saturation at most batch-busy fresh rows can be probed. No
        # larger age changes the chosen chunk, grants or time increment.
        old = recent.get(key)
        # A tied group can saturate the server immediately after idle.
        # The affine history has then been cleared, so retain this reset
        # state even if no low-population boundary is ever observed.
        if not saturated or not guards:
            if (key, age) in low:
                old = low[key, age]
            else:
                low[key, age] = point
        # Finite inner jumps may recur on a bounded orbit. Save a second
        # exact point only at a reset, never inside an affine segment.
        outer = None
        if ledger is not None and not guards:
            if (key, age) in resets:
                old, outer = resets[key, age]
            else:
                resets[key, age] = point, len(ledger.series)
        if old:
            drift = age-old[0]
            dt = now-old[2]
            served = done-old[3]
            assert served > 0 and served % r == 0 and dt == drift+served//r*period
            # For the i-th replay every relative age shifts by i*drift.
            # A reset on idle breaks this affine relation and clears recent.
            loops = None
            if drift:
                side = int(drift > 0)
                margin = min((g[side] for g in guards[old[6]:] if g[side] is not None),
                             default=None)
                if margin is not None:
                    loops = margin//abs(drift)
            segment = dict(start=old[1], steps=steps, start_ns=old[2], end_ns=now,
                           served=served, dt_ns=dt, drift_ns=drift, preempt=preempt-old[4],
                           hits=hits-old[5])
            if ledger is not None:
                # Every intermediate boundary has room for every possible
                # fresh probe. Treat the final suffix as a finite queue.
                tail = (ledger.n-fresh-max(cut, batch))//served
                loops = tail if loops is None else min(loops, tail)
            if loops is None:
                return dict(result="divergent" if drift else "bounded",
                            examined=examined, peak_seen=peak, n=n, age_ns=age, key=key, **segment)
            if enclose:
                path = guards[old[6]:]
                down = min(g[0] for g in path)
                up = min((g[1] for g in path if g[1] is not None), default=None)
                interval = old[0]-down, None if up is None else old[0]+up, drift
                group = returns.setdefault(key,{})
                if interval not in group:
                    group[interval] = dict(start=old[1],end=steps,served=served,dt_ns=dt)
                    if len(group)>1:
                        proof = enclosure(group,age)
                        if proof:
                            return dict(result="bounded",examined=examined,peak_seen=peak,n=n,
                                        age_ns=age,key=key,steps=steps,invariant=proof)
            if loops and trace is None:
                if jumps is not None:
                    jumps.append(dict(repeats=loops, **segment))
                if ledger is not None:
                    live, retry = ledger.repeat(live, retry, served, dt, drift, loops, outer)
                    low.clear()
                    if outer is not None:
                        resets.clear()
                fresh += loops*served
                done += loops*served
                now += loops*dt
                steps += loops*(steps-old[1])
                preempt += loops*segment["preempt"]
                hits += loops*segment["hits"]
                if enclose:
                    # Represent all the skipped traversals by the intersection
                    # of their translated guards, relative to the current age.
                    recent[key] = point
                    guards.append((down+min(drift,loops*drift),
                                   None if up is None else up-max(drift,loops*drift)))
                else:
                    recent.clear()
                    guards.clear()
                continue
        if limit and examined >= limit:
            return dict(result="unresolved", steps=steps, examined=examined, peak_seen=peak)
        if sample:
            recent[key] = point
        # Select an integer interval that preserves exactly this transition.
        before = fresh
        examined += 1
        steps += 1
        chunk = budget if n == 1 else max(fair, budget//n)
        room = budget
        pre = dec = False
        cost = 5000000
        victims, grants = [], []
        s = 0
        while room:
            if s < len(live):
                idx, p, d, c, out = live[s]
                k = min(chunk, room, p+out-c)
                while size(c+k)-size(c) > free:
                    a, b, z, e, f = live.pop()
                    free += size(e)
                    retry.append((a, b, z, f, e//page_size, free))
                    victims.append(a)
                    if ledger is not None:
                        ledger.pending[a][3] += 1
                    preempt += 1
                    if s == len(live):
                        break
                if s == len(live):
                    break
                hit = -1
            else:
                if victims or s >= batch or not (retry or waiting):
                    break
                if retry:
                    idx, p, d, out, full, right = retry[-1]
                    c = min(full, right)*page_size
                else:
                    idx = fresh
                    if fresh < len(burst):
                        p, d = burst[fresh]
                    else:
                        _, p, d = arrivals[(fresh-len(burst)) % r]
                    out = c = 0
                k = min(chunk, room, p+out-c)
                if size(p+out if reserve else c+k) > free:
                    break
                hit = c
                hits += c
                free -= size(c)
                if retry:
                    retry.pop()
                else:
                    fresh += 1
                    waiting -= 1
                live.append(None)
            debit = size(c+k)-size(c)
            free -= debit
            if debit and retry:
                retry = [(*row[:-1], max(0, row[-1]-debit)) for row in retry]
            room -= k
            cost += 40000*k+k*(2*c+k+1)//2
            pre |= c < p
            dec |= out > 0 and c+k == p+out
            out += c+k == p+out
            live[s] = (idx, p, d, c+k, out)
            if ledger is not None:
                item = ledger.pending.setdefault(idx,[now,None,0,0,0])
                item[2] += max(0,hit)
                item[4] += k
            if trace is not None:
                grants.append(f"{idx},{k},{c+k},{hit}")
            s += 1
        assert s and len(live)+len(retry) <= batch
        if probe:
            # Preserve the effective chunk, and availability of every
            # successful admission. A missing row matters only if it
            # could obtain a grant before this round stops.
            k = min(chunk, budget)
            lo = max(budget//(k+1)+1, busy+fresh-before)
            hi = None if k <= fair else budget//k
            if room and s < batch and not victims and not retry and not waiting:
                p = arrivals[(fresh-len(burst)) % r][1]
                if size(p if reserve else min(p, room, k)) <= free:
                    hi = n
        else:
            lo = max(cut, batch) if saturated else n
            hi = None if saturated else n
        left = arrival(head+max(0, lo-busy-prefix)-1)
        right = None if hi is None else arrival(head+hi-busy-prefix)-1
        if sample:
            guards.append((age-left, None if right is None else right-age))
        else:
            # Only saturated states may be omitted between checkpoints.
            assert right is None
            guards[-1] = min(guards[-1][0], age-left), guards[-1][1]
        start = now
        after = free
        now += cost if clock == "position" else 5000000*(pre+dec)
        remaining = []
        for row in live:
            if ledger is not None:
                ledger.commit(row, now)
            if row[4] == row[2]:
                free += size(row[3])
                done += 1
            else:
                remaining.append(row)
        live = remaining
        if _point is not None:
            crossed, head = divmod(max(0,fresh-len(burst)),r)
            dest = (max(0,len(burst)-fresh), head, tuple(row[1:] for row in live),
                    tuple(row[1:] for row in retry))
            return dest, now-crossed*period, n, right, now-start
        if trace is not None:
            trace.append(" ".join(map(str, ["S", steps, start, after,
                          *(f"-{i}" for i in victims), *grants, "F", free, now])))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("job", type=argparse.FileType())
    jumps = []
    answer = decide(**json.load(ap.parse_args().job), jumps=jumps)
    print(json.dumps(dict(answer, jumps=jumps)))
