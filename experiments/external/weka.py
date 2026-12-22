"""Prepare fixed AgentX tasks from the first WEKA shard using no replay outcomes.

The stream, group, barrier and prompt scope rules follow ai-dynamo/aisim
2eb0868a65e145d853132cdef86daf26354c1add, crates/core/src/replay/loadgen/weka.rs.
This converter targets the pinned shard, whose recorded times are integer ms.
"""
from collections import Counter, defaultdict
import heapq
import json

def ms(sec):
    assert round(sec, 3) == sec
    return round(sec * 1000)


def lcp(a, b):
    return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))


class Request:
    def __init__(self, row, outer, inner=-1):
        self.key = (outer, inner)
        self.order = outer if inner < 0 else inner
        self.name = f"outer:{outer}" + ("" if inner < 0 else f":inner:{inner}")
        self.t = ms(row["t"])
        self.end = self.t + ms(row["api_time"])
        self.raw = row
        self.model = row["model"]
        self.p, self.d = row["in"], row["out"]
        self.hashes = row["hash_ids"]
        assert self.p == len(self.hashes) * 64 and self.p >= 1 and self.d >= 1
        assert self.p + self.d <= 262144
        self.edges = []


    def edge(self, predecessor, kind, delay=0):
        self.edges.append((predecessor, kind, max(delay, 0)))


def streams(requests):
    """Recover conversations in one scope from prompt extensions and overlapping API calls."""
    rows = sorted(requests, key=lambda r: (r.t, r.order))
    first, rest = rows[0], rows[1:]
    preamble = []
    if rest and not any(lcp(first.hashes, r.hashes) for r in rest):
        if first.d <= 64 or all(set(first.hashes).isdisjoint(r.hashes) for r in rest):
            preamble, rows = [first], rest
    chains = []
    forks = defaultdict(list)
    for r in rows:
        candidates = [c for c in chains if c[-1].model == r.model and c[-1].end <= r.t
                      and c[-1].hashes == r.hashes[:len(c[-1].hashes)]]
        if candidates:
            max(candidates, key=lambda c: len(c[-1].hashes)).append(r)
            continue
        if chains:
            tail = max((c[-1] for c in chains),
                       key=lambda t: (lcp(t.hashes, r.hashes), len(t.hashes)))
            if lcp(tail.hashes, r.hashes):
                forks[tail].append(len(chains))
        chains.append([r])

    # Join a continuation that rewrites the end of the previous prompt.
    owners = {c[-1]: i for i, c in enumerate(chains)}
    pending = set(forks)
    while pending:
        tail = min(pending, key=lambda t: t.name)
        pending.remove(tail)
        if tail not in owners:
            continue
        choices = []
        for idx in forks[tail]:
            if not chains[idx]:
                continue
            r = chains[idx][0]
            overlap = lcp(tail.hashes, r.hashes)
            if r.model == tail.model and r.t >= tail.end and (
                    r.t - tail.end <= 3_600_000 or overlap * 2 >= len(tail.hashes)):
                choices.append((overlap, -r.t, -idx))
        if not choices:
            continue
        winner = -max(choices)[2]
        owner = owners.pop(tail)
        chains[owner].extend(chains[winner])
        chains[winner] = []
        new = chains[owner][-1]
        owners[new] = owner
        for idx in forks[tail]:
            if chains[idx] and new.t <= chains[idx][0].t and lcp(new.hashes, chains[idx][0].hashes):
                forks[new].append(idx)
                pending.add(new)
    live = [c for c in chains if c]
    live[0][:0] = preamble
    return live


def link_scope(chains, label):
    """Sequence, cross-stream replay barriers, and scope of the shared first message."""
    for i, chain in enumerate(chains):
        prev = None
        for pos, r in enumerate(chain):
            r.stream = label if i == 0 else f"{label}:worker:{i-1}"
            r.turn = pos
            if prev:
                r.edge(prev, "sequence", r.t - prev.end)
            common = lcp(prev.hashes, r.hashes) if prev else 0
            r.shared = min(prev.shared, common) if common else len(r.hashes)
            prev = r
            frontier = []
            for other in chains:
                if other is chain:
                    continue
                seen = [q for q in other if q.t < r.t and q.end <= r.t]
                if seen:
                    frontier.append(max(seen, key=lambda q: (q.end, q.t, q.name)))
            for q in frontier:
                if not any(q.t < x.t and q.end <= x.t for x in frontier):
                    r.edge(q, "barrier")


def graph(play):
    assert play["block_size"] == 64 and play["hash_id_scope"] == "local"
    rows = play["requests"]
    chains = streams([Request(x, i) for i, x in enumerate(rows) if "requests" not in x])
    main = chains[0]
    link_scope(chains, "root")
    groups = defaultdict(list)

    def group(kind, order, start, end, children):
        parents = [r for r in main if r.order < order]
        assert parents or kind == "flat"
        parent = parents[-1] if parents else main[0]
        join = min((r for r in main if r.order > order and r.t >= end),
                   key=lambda r: r.order, default=None)
        groups[kind, parent, join].append((start, children))

    for chain in chains[1:]:
        group("flat", chain[0].order, chain[0].t, max(r.end for r in chain), [chain])
    for i, x in enumerate(rows):
        if "requests" not in x:
            continue
        start = ms(x["t"])
        children = streams([Request(z, i, j) for j, z in enumerate(x["requests"])])
        assert min(c[0].t for c in children) >= start
        link_scope(children, f"subagent:{i}:{x['agent_id']}")
        group("subagent", i, start, start + x["duration_ms"], children)
        chains.extend(children)

    for (_, parent, join), members in groups.items():
        start = min(t for t, _ in members)
        overlaps = parent.end > parent.t and start < parent.end
        for _, children in members:
            for chain in children:
                first = chain[0]
                if overlaps:
                    first.edge(parent, "dispatch", first.t - parent.t)
                else:
                    first.edge(parent, "spawn", first.t - start)
                if join and join.turn > parent.turn:
                    join.edge(chain[-1], "join")
    return chains


def schedule(chains):
    """Substitute send(p) = max(done(q) + gap[q,p]) into dispatch edges."""
    rows = {r.key: r for chain in chains for r in chain}
    followers = defaultdict(list)
    pending = Counter()
    ready = []
    for r in rows.values():
        for p, _, _ in r.edges:
            followers[p].append(r)
        pending[r] = len(r.edges)
        if not r.edges:
            heapq.heappush(ready, r.key)
    start = min(r.t for r in rows.values())
    ordered = []
    while ready:
        r = rows[heapq.heappop(ready)]
        ordered.append(r)
        delay = defaultdict(int)
        floor = 0 if r.edges else r.t - start
        for p, kind, wait in r.edges:
            if kind != "dispatch":
                delay[p] = max(delay[p], wait)
            elif p.delay:
                for q, gap in p.delay.items():
                    delay[q] = max(delay[q], gap + wait)
            else:
                floor = max(floor, p.release + wait)
        r.earliest = max((p.earliest + gap for p, gap in delay.items()), default=floor)
        assert not delay or r.earliest >= floor, (r.name, floor, r.earliest)
        r.delay = delay
        r.release = 0 if delay else floor
        for child in followers[r]:
            pending[child] -= 1
            if not pending[child]:
                heapq.heappush(ready, child.key)
    assert len(rows) == len(ordered)
    return ordered


def convert(src, target):
    import pyarrow.parquet as pq
    offset = rid = kept = 0
    with target.open('w') as output:
        for batch in pq.ParquetFile(src).iter_batches(batch_size=1, use_threads=False):
            play, = batch.to_pylist()
            rows = [json.loads(item) for item in play["requests"]]
            children = [q for r in rows for q in r.get("requests", [])]
            if max(q["in"]+q["out"] for q in rows+children if "in" in q)>262144:
                continue
            kept += 1
            if kept<=40:
                continue
            tree = kept-41
            play["requests"] = rows
            chains = graph(play)
            ordered = schedule(chains)
            labels = {}
            for chain in chains:
                for r in chain:
                    r.pages = []
                    for i,h in enumerate(r.hashes):
                        key = (None if i<r.shared else r.stream, h)
                        base = 4*labels.setdefault(key,offset+len(labels))
                        r.pages.extend(range(base,base+4))
            offset += len(labels)
            for r in ordered:
                r.id = rid
                rid += 1
                front = [tree,r.release*1_000_000,r.p,r.d,len(r.delay)]
                for pred, delay in sorted(r.delay.items(),key=lambda x:x[0].id):
                    front.extend([pred.id,delay*1_000_000])
                print(*front,len(r.pages),*r.pages,file=output)
    assert kept==76 and rid==2868
