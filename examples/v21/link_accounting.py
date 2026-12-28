"""Independent Q24 service accounting for C27a weighted links. Small tables only."""
from collections import Counter, defaultdict
from fractions import Fraction

Q = 1 << 24


def _decimal(q, key, t, row, field, units, scale):
    # Only the printed long-double projection is approximate. Never use that
    # projection as input to the next tick or to the completion test.
    logged = Fraction(str(row[field]))
    if abs(logged * scale - units) * 10**15 > abs(units):
        q.eq("slices", key, t, field, str(Fraction(units, scale)), str(logged))


def _devices(rows, q, wire, batches):
    nodes = q.index(rows["device_nodes"], "device_nodes", ("round", "node"), "start_ns")
    receipts = Counter()
    ends = Counter()
    for (rid, node), r in nodes.items():
        t, end, s = r["start_ns"], r["end_ns"], r["serial"]
        batch = batches.get(rid)
        q.eq("device_nodes", (rid, node), t, "batch", True, batch is not None and
             (r["stage"], r["worker"]) == (batch["stage"], batch["worker"]) and
             batch["start_ns"] <= t <= end)
        for parent in str(r["after"]).split():
            prev = nodes.get((rid, int(parent)))
            q.eq("device_nodes", (rid, node), t, "parent retired", True,
                 prev is not None and prev["end_ns"] <= t)
        if s >= 0:
            receipts[s] += 1
            packet = wire.get(s)
            q.eq("device_nodes", (rid, node), end, "receipt", (rid, end, r["bytes"]),
                 (packet["round"], packet["end_ns"], packet["bytes"]) if packet else None)
        ends[rid] = max(end, ends[rid])
    for s, w in wire.items():
        q.eq("wire", s, w["end_ns"], "device receipts", 1, receipts[s])
    for rid, r in batches.items():
        if r["scope"].startswith("flow_"):
            expected = r["start_ns"] + r["ns"]
            q.eq("rounds", rid, expected, "device completion", expected, ends.get(rid))


def account(rows, q, commands, dispatch, page, drain, links, policy, loans):
    if policy not in ("whole", "fifo", "long") or not links:
        raise ValueError("need a weighted topology and whole/fifo/long policy")
    if any(setup < 0 or rate <= 0 for setup, rate in links):
        raise ValueError("invalid link price")
    wire = q.index(rows.get("wire", ()), "wire", ("serial",), "ready_ns")
    batches = {r["round"]: r for r in rows["rounds"]}
    if "device_nodes" in rows:
        _devices(rows, q, wire, batches)
    owners = {**commands, **wire}
    for s in commands.keys() & wire.keys():
        q.eq("wire", s, wire[s]["ready_ns"], "unique serial", True, False)
    for s, r in wire.items():
        q.eq("wire", s, r["ready_ns"], "batch", True, r["round"] in batches)
    key_fields = ("serial", "part", "ordinal")
    hops = q.index(rows["hops"], "hops", key_fields, "ready_ns")
    volume, priority, left = {}, {}, {}
    wake, retire = defaultdict(set), defaultdict(set)
    boundaries = defaultdict(set)
    paths = defaultdict(dict)
    for key, h in hops.items():
        s, part, n = key
        link, ready, first, end = (h[x] for x in ("link", "ready_ns", "start_ns", "end_ns"))
        if s not in owners or not 0 <= link < len(links):
            q.eq("hops", key, ready, "owner and link", True, False)
            continue
        setup, price = links[link]
        a = ready + setup
        q.eq("hops", key, ready, "lifetime", True, 0 <= ready <= a <= first < end <= drain)
        r = owners[s]
        paged = r["kind"] == "pd" and policy != "whole"
        if paged and r["id"] in dispatch:
            priority[key] = dispatch[r["id"]]["prompt"] if policy == "long" else 0
        volume[key] = page if paged else r["bytes"]
        left[key] = volume[key] * price * Q
        paths[s, part][n] = link
        wake[link, a].add(key)
        retire[link, end].add(key)
        boundaries[link].update((a, end))
        if n or part:
            prev = (s, part, n - 1) if n else (s, part - 1, 0)
            expected = hops[prev]["end_ns"] if prev in hops else None
        else:
            expected = r["ready_ns"] if s in wire else r["queued_ns"]
        q.eq("hops", key, ready, "ready_ns", expected, ready)

    for s, r in owners.items():
        t = r["ready_ns"] if s in wire else r["queued_ns"]
        parts = r["pages"] if r["kind"] == "pd" and policy != "whole" else 1
        actual = sorted(p for serial, p in paths if serial == s)
        q.eq("hops", s, t, "parts", list(range(parts)), actual)
        for p in actual:
            path = paths[s, p]
            q.eq("hops", (s, p), t, "ordinals", list(range(len(path))), sorted(path))
            if p:
                q.eq("hops", (s, p), t, "part path", paths.get((s, 0)), path)
        final = paths.get((s, parts-1), {})
        if final:
            end = hops[s, parts-1, max(final)]["end_ns"]
            q.eq("wire" if s in wire else "commands", s, end, "end_ns", end, r["end_ns"])

    slices, weights = defaultdict(dict), {}
    for row in rows["slices"]:
        key = tuple(row[x] for x in key_fields)
        a, b, link, w = (row[x] for x in ("start_ns", "end_ns", "link", "weight"))
        if key not in left or link != hops[key]["link"] or not 0 <= a < b <= drain:
            q.eq("slices", key, a, "hop/link/interval", True, False)
            continue
        group = slices[link, a]
        q.eq("slices", key, a, "unique", True, key not in group)
        q.eq("slices", key, a, "weight", weights.setdefault(key[0], w if key[0] in wire else 1), w)
        q.eq("slices", key, a, "positive weight", True, w > 0)
        group[key] = row
        boundaries[link].update((a, b))

    started, shared = {}, Counter()
    mixed, pd_pair, joint = 0, 0, 0
    first_joint = first_mixed = None
    for link, times in boundaries.items():
        active = set()
        edges = sorted(times)
        scale = links[link][1] * Q
        for a, b in zip(edges, edges[1:]):
            active.difference_update(retire[link, a])
            active.update(wake[link, a])
            # Only the PD queue is serialized. A started part wins until
            # retirement, then longest prompt (if requested), ready time, id.
            waiting = active & priority.keys()
            running = active - waiting
            if waiting:
                running.add(min(waiting, key=lambda k: (k not in started, -priority[k],
                                                       hops[k]["ready_ns"], k)))
            group = slices.get((link, a), {})
            q.eq("slices", link, a, "serving hops", sorted(running), sorted(group))
            if not group:
                continue
            total = sum(row["weight"] for row in group.values())
            q.eq("slices", link, a, "representable total", True, 0 < total <= page * Q)
            if total <= 0:
                continue
            for key, row in sorted(group.items()):
                q.eq("slices", key, a, "end_ns", b, row["end_ns"])
                q.eq("slices", key, a, "total_weight", total, row["total_weight"])
                if key not in started:
                    started[key] = a
                    q.eq("hops", key, a, "start_ns", a, hops[key]["start_ns"])
                rate = (page * Q * row["weight"]) // total
                if rate <= 0:
                    q.eq("slices", key, a, "positive service", True, False)
                    continue
                due = a + (left[key] + rate - 1) // rate
                if due <= b:
                    q.eq("hops", key, due, "completion", due, hops[key]["end_ns"])
                    q.eq("slices", key, due, "last tick", due, b)
                work = min(left[key], rate * (b - a))
                left[key] -= work
                _decimal(q, key, b, row, "served_bytes", work, scale)
                _decimal(q, key, b, row, "remaining_bytes", left[key], scale)
                if len(group) > 1:
                    shared[key] += b - a
            # Durations are charged once per link interval, not per flow.
            pd = [commands[s] for s, _, _ in group if s in commands and commands[s]["kind"] == "pd"]
            reduce = [wire[s] for s, _, _ in group if s in wire and wire[s]["kind"] == "reduce"]
            if len(pd) > 1:
                pd_pair += b - a
            if pd and reduce:
                mixed += b - a
                first_mixed = a if first_mixed is None else min(a, first_mixed)
                ds = {r["d"] for r in pd}
                matched = {batches[r["round"]]["worker"] for r in reduce
                           if r["round"] in batches and batches[r["round"]]["stage"] == "D"} & ds
                for start, end, workers in loans:
                    lo, hi = max(a, start), min(b, end)
                    if lo < hi and matched.intersection(workers):
                        joint += hi - lo
                        first_joint = lo if first_joint is None else min(lo, first_joint)

    evidence = []
    for key, remaining in sorted(left.items()):
        h = hops[key]
        q.eq("hops", key, h["end_ns"], "remaining_Q24", 0, remaining)
        link = h["link"]
        wait = h["start_ns"] - h["ready_ns"] - links[link][0]
        evidence.append(dict(h, bytes=volume[key], wait_ns=wait, shared_ns=shared[key],
                             traffic=owners[key[0]]["kind"]))
    return dict(hop_count=len(hops), device_nodes_checked="device_nodes" in rows,
                pd_pd_link_ns=pd_pair, pd_reduce_link_ns=mixed,
                first_pd_reduce_ns=first_mixed, loan_pd_reduce_link_ns=joint,
                first_loan_pd_reduce_ns=first_joint, evidence=evidence)


def samples(report, study_id, cell, arm, *, links=None, rerouted=()):
    """Produce F's per-link synthetic observations, never hardware observations."""
    changed = set(rerouted)
    selected = None if links is None else {int(link) for link in links}
    for h in report["network"]["evidence"]:
        if selected is not None and h["link"] not in selected:
            continue
        scope = ("rerouted" if h["serial"] in changed else "shared" if h["shared_ns"]
                 else "queued" if h["wait_ns"] else "isolated")
        src = (study_id, cell, arm, h["serial"], h["part"], h["ordinal"], h["link"])
        yield dict(h, kind="synthetic", scope=scope, source="/".join(map(str, src)),
                   ns=h["end_ns"] - h["ready_ns"])
