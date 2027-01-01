"""V25 strict repricing adapted to sf29/v2 ordered Fast and pinned native audits.

Only a trusted cold run may seed a plan. Every quotation gets its own release
heap. No scheduler, page pool, original token stream or per-token timings are
needed once the work and admission history has been compiled.
"""
from collections import defaultdict
from dataclasses import dataclass
from heapq import heapify, heappop, heappush
from itertools import zip_longest

from ..api import check_queue, effective_config, fingerprint
from ..fast import TARGETS, VERSION, _source_id
from ..intervals import SOURCE_CHECKS
from ..native.contract import COMMIT, check_price, validate
from ..native.engine import VERSIONS
from ..native.pricing import Clock, LIMIT_NS, profile
from .fixed import crossing, series


def _origin(case, audit, cfg, spec):
    if (audit["receipt_format"] != "sf29/v2" or audit["audit"] is not True
            or audit["fallback"] is not None or audit["semantics"]["victims"] != "ordered"):
        raise ValueError("expected an ordered sf29/v2 run --audit without fallback")
    if (audit["case_sha256"] != fingerprint(case) or audit["config"] != case["config"]
            or audit["clock"] != case["clock"] or audit["effective_config"] != cfg
            or audit["profile"] != spec or audit["clock_rule"] != "virtual-" + spec["kind"]):
        raise ValueError("reference input, clock or effective configuration differs")

    backend = audit["backend"]
    if backend == "fast" and audit["requested_backend"] == "fast":
        rt = audit["fast_runtime"]
        target = rt["target"]
        if (target not in TARGETS or audit["version"] != VERSION
                or audit["source_sha256"] != _source_id() or not audit["binary_sha256"]
                or rt["single_prefill_exempt"] != (target != "0.30.0")
                or rt["queue"] != ("fcfs_deque" if cfg["policy"] == "fcfs" else "priority_heap")):
            raise ValueError("expected a matching Fast source, version and scheduler target")
    elif backend == "pr:native" and audit["requested_backend"] == "native":
        rt = audit["native_runtime"]
        target = COMMIT[:8]
        if (not audit["cold_start"] or audit["version"] != COMMIT or rt["commit"] != COMMIT
                or fingerprint(rt["source_checks"]) != SOURCE_CHECKS or rt["versions"] != VERSIONS
                or rt["data_parallel_size"] != 1 or rt["external_prefill_gate"] or rt["adaptive"]
                or not rt["local_prefill_gate"] or rt["local_prefill_interval"] != cfg["prefill_schedule_interval"]
                or rt["model"] != "llama-8192" or rt["runner"] != "SimulatedModelRunner"
                or rt["scheduler"] != "Scheduler" or rt["provider"] != "LinearTimingProvider"
                or rt["clock"] != "VirtualClock" or rt["worker_blocks"] != [cfg["page_size"]]
                or rt["hash_block_size"] != cfg["page_size"] or audit["spans"]
                or audit["counters"]["schedule_source"] != "observed"):
            raise ValueError("expected a cold unmerged a772dcc2 native audit with matching source pins")
    else:
        raise ValueError("history reprice requires --backend fast or a772dcc2 --backend native")
    interval = cfg["prefill_schedule_interval"] if target == COMMIT[:8] else 1
    cold = dict(prefill_capacity_bound=False)
    if target == COMMIT[:8]:
        cold.update(num_executed_steps=0, last_prefill_step=-interval)
    if (rt["config"] != cfg or rt["profile"] != spec or audit["local_prefill_interval"] != interval
            or audit["cadence"]["start"] != cold or not check_queue(case, audit)):
        raise ValueError("reference runtime, cold state or ordered queue keys differ")
    return target


@dataclass(slots=True)
class _Segment:
    step: int
    submit: tuple
    admissions: list
    first: list
    finish: list
    shape: tuple
    length: int = 1


def _compile(graph, audit, cfg, spec):
    rows = audit["rows"]
    steps = audit["steps"]
    counters = audit["counters"]
    covered = sum(span["length"] for span in audit["spans"])
    if (not steps or len(steps) != counters["logical_steps"] or covered != counters["covered_steps"]
            or counters["schedule_calls"] + covered != len(steps)):
        raise ValueError("expected complete, expanded logical steps")

    index = {}
    prompts = []
    for i, (src, row) in enumerate(zip(graph.rows, rows, strict=True)):
        hits = row["admission_hits"]
        if (src["id"] != row["id"] or src["output_ids"] != row["output_ids"]
                or len(row["token_ns"]) != len(src["output_ids"]) or not hits
                or hits[0] != [row["admit_ns"], row["hit_tokens"]]
                or len(hits) != row["preemptions"] + 1
                or sum(h for _, h in hits) != row["cumulative_hit_tokens"]
                or not row["arrival_ns"] <= row["submitted_ns"] <= row["admit_ns"] < row["first_ns"]
                or row["first_ns"] != row["token_ns"][0] or row["finish_ns"] != row["token_ns"][-1]):
            raise ValueError(f"inconsistent request row {i}")
        index[src["id"]] = i
        prompts.append(len(src["prompt_ids"]))

    submit = defaultdict(list)
    for uid, _, _ in audit["queue_keys"]:
        i = index[uid]
        submit[rows[i]["submitted_ns"]].append(i)
    # Only the first scheduling call at a timestamp submits new requests.
    # A priority victim may force another call at that exact same timestamp.
    running = {}
    admissions = [0] * len(rows)
    computed = [0] * len(rows)
    emitted = [0] * len(rows)
    segments = []
    fee = Clock(spec)
    active = prev = empty = pages = 0
    for t, step in enumerate(steps, 1):
        start, end = step["start_ns"], step["end_ns"]
        grants, victims = step["grants"], step["victims"]
        group = tuple(submit.pop(start, ()))
        if (step["step"] != t or type(start) != int or type(end) != int
                or not prev <= start <= end < LIMIT_NS or (active and start != prev)
                or (not active and not group)
                or (not grants and not (victims and cfg["policy"] == "priority"))):
            raise ValueError(f"invalid clock or empty step {t}")
        active += len(group)
        pages += step["new_blocks"]
        for uid in victims:
            i = index[uid]
            if i not in running:
                raise ValueError(f"unexpected victim at step {t}")
            del running[i]

        seen = set()
        fresh, first, finish = [], [], []
        p = d = kv = budget = 0
        for uid, k in grants:
            i = index[uid]
            row = rows[i]
            if (i in seen or type(k) != int or k < 1 or row["submitted_ns"] > start
                    or emitted[i] == len(row["token_ns"])):
                raise ValueError(f"invalid grant at step {t}")
            seen.add(i)
            budget += k
            if i not in running:
                if victims or admissions[i] >= len(row["admission_hits"]):
                    raise ValueError(f"unexpected admission at step {t}")
                at, h = row["admission_hits"][admissions[i]]
                if (at != start or type(h) != int or h < 0 or h % cfg["page_size"]
                        or (h and not cfg["apc"])):
                    raise ValueError(f"invalid admission at step {t}")
                admissions[i] += 1
                fresh.append((i, h))
                running[i] = h
            c = running[i]
            if c < prompts[i]:
                p += k
            else:
                d += 1
                kv += c + k
            running[i] += k
            computed[i] += k
            goal = prompts[i] + emitted[i]
            if running[i] > goal:
                raise ValueError(f"grant exceeds available tokens at step {t}")
            if running[i] == goal:
                if row["token_ns"][emitted[i]] != end:
                    raise ValueError(f"delivery time differs at step {t}")
                emitted[i] += 1
                if emitted[i] == 1:
                    first.append(i)
                if emitted[i] == len(row["token_ns"]):
                    finish.append(i)

        shape = (p, d, kv)
        if (len(running) > cfg["max_seqs"] or budget > cfg["budget"]
                or (spec["kind"] == "linear" and step["price_shape"] != list(shape))
                or end - start != (fee.device_ns(*shape) if grants else 0)):
            raise ValueError(f"invalid grant shape or original charge at step {t}")
        empty += int(not grants)
        for i in finish:
            del running[i]
        active -= len(finish)
        prev = end

        # Inside a segment there are no submissions, admissions, first outputs
        # or completions. Consecutive decode charges form an arithmetic series.
        last = segments[-1] if segments else None
        if (last and not (group or fresh or victims or last.first or last.finish)
                and p == 0 and d and last.shape == (0, d, kv - last.length*d)):
            last.length += 1
            last.first, last.finish = first, finish
        else:
            segments.append(_Segment(t, group, fresh, first, finish, shape))

    if (running or submit or active or empty != counters["empty_steps"]
            or len(steps) - empty != counters["executed_steps"] or pages != counters["new_blocks"]
            or any(admissions[i] != len(row["admission_hits"]) or computed[i] != row["computed_tokens"]
                   or emitted[i] != len(row["token_ns"]) for i, row in enumerate(rows))):
        raise ValueError("incomplete reference drain, admissions or grant totals")
    return segments, computed


class Plan:
    """One reference schedule with a fresh causal frontier for every price."""
    def __init__(self, graph, cfg, target, segments, computed):
        self.config = cfg
        self.target = target
        self.segments = segments
        self.computed = computed
        self.ids = tuple(r["id"] for r in graph.rows)
        self.roots = [(r["arrival_ns"], i) for i, r in enumerate(graph.rows) if not graph.parents[i]]
        heapify(self.roots)
        self.fanin = tuple(map(len, graph.parents))
        self.children = [tuple((j, graph.parents[j][i]) for j in kids)
                         for i, kids in enumerate(graph.children)]

    def quote(self, clock):
        spec = profile(clock)
        check_price(spec, self.config)
        fee = Clock(spec)
        pending = self.roots.copy()
        remaining = list(self.fanin)
        bounds = [0] * len(self.ids)
        rows = [None] * len(self.ids)
        active = now = 0

        def reject(reason, step, **detail):
            return dict(certified=False, profile=spec, reason=reason, step=step,
                        valid_through_step=step-1, **detail)

        def submit(expected, step, at):
            actual = []
            while pending and pending[0][0] <= at:
                release, i = heappop(pending)
                actual.append(i)
                rows[i] = dict(id=self.ids[i], arrival_ns=release, submitted_ns=at,
                               admission_hits=[], cumulative_hit_tokens=0,
                               computed_tokens=self.computed[i])
            for old, new in zip_longest(expected, actual):
                if old == new:
                    continue
                reason = ("missing_submission" if new is None else
                          "extra_submission" if old is None else "submission_order")
                return reject(reason, step, start_ns=at, id=self.ids[old if new is None else new],
                              expected_ids=[self.ids[i] for i in expected],
                              actual_ids=[self.ids[i] for i in actual],
                              next_release_ns=pending[0][0] if pending else None)

        for block in self.segments:
            if not active:
                now = max(now, pending[0][0])
            issue = submit(block.submit, block.step, now)
            if issue:
                return issue
            active += len(block.submit)
            for i, h in block.admissions:
                row = rows[i]
                if not row["admission_hits"]:
                    row.update(admit_ns=now, hit_tokens=h)
                row["admission_hits"].append([now, h])
                row["cumulative_hit_tokens"] += h

            p, d, kv = block.shape
            cost = fee.device_ns(p, d, kv) if p or d else 0
            slope = d * fee.dk
            end = now + series(cost, slope, block.length)
            horizon = pending[0][0] if pending else LIMIT_NS
            if end >= horizon:
                # A release exactly at the last end belongs to the next block.
                n = crossing(cost, slope, horizon - now)
                boundary = now + series(cost, slope, n)
                if boundary >= LIMIT_NS:
                    return reject("precision_limit", block.step + n - 1, end_ns=boundary)
                if n < block.length:
                    return submit((), block.step + n, boundary)
            now = end
            for i in block.first:
                rows[i]["first_ns"] = now
            for i in block.finish:
                rows[i].update(finish_ns=now, preemptions=len(rows[i]["admission_hits"])-1)
                active -= 1
                for j, lag in self.children[i]:
                    bounds[j] = max(bounds[j], now + lag)
                    if bounds[j] >= LIMIT_NS:
                        return reject("release_limit", block.step + block.length - 1,
                                      id=self.ids[j], release_ns=bounds[j])
                    remaining[j] -= 1
                    if not remaining[j]:
                        heappush(pending, (bounds[j], j))
        return dict(certified=True, profile=spec, rows=rows, logical_steps=block.step+block.length-1)


def prepare(case, audit):
    """Compile a trusted full audit, validating all original prices and endpoints."""
    graph = validate(case)
    cfg = effective_config(case["config"])
    spec = profile(case["clock"])
    target = _origin(case, audit, cfg, spec)
    segments, computed = _compile(graph, audit, cfg, spec)
    plan = Plan(graph, cfg, target, segments, computed)
    source = plan.quote(spec)
    if not source["certified"]:
        raise ValueError(f"inconsistent reference schedule: {source}")
    for observed, row in zip(source["rows"], audit["rows"], strict=True):
        if any(v != row[k] for k, v in observed.items()):
            raise ValueError(f"inconsistent reference endpoints for {row['id']!r}")
    return plan
