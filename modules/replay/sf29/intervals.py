"""Offline first-divergence bounds for a pinned native run at interval one.

The audit must come from a trusted cold start, with the same script and
deterministic virtual executor. See PORTABILITY.md for the observable contract.
"""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import inf


TARGET = "a772dcc2fc59a838d5ec3f3f56b9588aa0929d98"
# SHA256 of canonical JSON for the pinned a772dcc2 source manifest.
SOURCE_CHECKS = "bf8daf9254071147d1bfc5b8e25d611e1459dbabb7fb591877a36f82435c53bd"


def _digest(obj):
    data = json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":"))
    return sha256(data.encode()).hexdigest()


class _Ineligible(ValueError):
    pass


def _require(ok, reason):
    if not ok:
        raise _Ineligible(reason)


def _qualify(case, r, fingerprint):
    _require(r["version"] == TARGET and r["native_runtime"]["commit"] == TARGET,
             "expected a772dcc2")
    rt = r["native_runtime"]
    _require(_digest(rt["source_checks"]) == SOURCE_CHECKS, "native source pins differ")
    _require(r["receipt_format"] == "sf29/v2" and r["backend"] == "pr:native"
             and r["requested_backend"] == "native" and r["fallback"] is None
             and r["audit"] is True and r["semantics"]["victims"] == "ordered"
             and not r["spans"], "expected full ordered native audit")
    cfg = dict(policy="fcfs", long_prefill_token_threshold=0, prefill_schedule_interval=1)
    cfg.update(case["config"])
    _require(r["case_sha256"] == fingerprint and r["clock"] == case["clock"]
             and cfg == r["effective_config"] == rt["config"], "case or configuration differs")
    _require(rt["data_parallel_size"] == 1 and not rt["external_prefill_gate"]
             and rt["local_prefill_gate"] and not rt["adaptive"]
             and rt["local_prefill_interval"] == r["local_prefill_interval"] == 1
             and cfg["prefill_schedule_interval"] == 1
             and r["cadence"]["start"] == dict(num_executed_steps=0, last_prefill_step=-1,
                                                 prefill_capacity_bound=False),
             "expected cold single-instance baseline with no external gate")
    _require(rt["model"] == "llama-8192" and rt["runner"] == "SimulatedModelRunner"
             and rt["scheduler"] == "Scheduler" and rt["worker_blocks"] == [cfg["page_size"]]
             and rt["hash_block_size"] == cfg["page_size"]
             and cfg["policy"] in ("fcfs", "priority") and cfg["budget"] >= cfg["max_seqs"],
             "unsupported model, KV layout or scheduler")
    counts = r["counters"]
    _require(len(r["steps"]) == counts["logical_steps"] == counts["schedule_calls"]
             and counts["covered_steps"] == 0 and counts["schedule_source"] == "observed",
             "incomplete step audit")
    return cfg


def _last_chunk(step, free_before, running, undo, cfg):
    """No successful prefill, last victim a chunk. Did it evict itself?"""
    victims = step["victims"]
    last = victims[-1]
    if len(running) > len(victims) + len(step["grants"]):
        return True, dict(id=last, kind="unserved_survivor")

    # No admissions on preemption. Pool growth plus all new blocks, including
    # withdrawn ones, is exactly the number of pages returned by the victims.
    free = step["free_after_alloc"]
    total = free - free_before + step["new_blocks"]
    page = cfg["page_size"]

    def bounds(rid):
        c = running[rid]
        extra = undo[rid]["new_blocks"] if rid in undo else 0
        owned = (c + page - 1) // page + extra
        private = int(c % page != 0) + extra if cfg["apc"] else owned
        return private, owned

    low, high = bounds(last)
    left = right = total
    for rid in victims[:-1]:
        minimum, maximum = bounds(rid)
        left -= maximum
        right -= minimum
    low, high = max(low, left), min(high, right)
    _require(low <= high, f"inconsistent page returns at step {step['step']}")
    # A self-eviction ends the scan. Otherwise a decoder which had zero
    # free pages retries successfully, spending at least one returned page.
    result = True if free >= high else False if free < low else None
    return result, dict(id=last, kind="last_victim_pages", free=free,
                        total_returned=total, last_returned=[low, high])


def _facts(case, r, cfg):
    inputs = {req["id"]: req for req in case["requests"]}
    rows = {row["id"]: row for row in r["rows"]}
    _require(rows.keys() == inputs.keys() and len(rows) == len(case["requests"])
             and len(rows) == len(r["rows"]) == len(r["queue_keys"]),
             "incomplete request audit")
    for rid, row in rows.items():
        _require(row["output_ids"] == inputs[rid]["output_ids"]
                 and len(row["token_ns"]) == len(row["output_ids"])
                 and len(row["admission_hits"]) == row["preemptions"] + 1,
                 f"incomplete output or admissions for {rid!r}")
    # queue_keys is the observed submission order, including dependency joins.
    arrivals = iter(rows[rid]["submitted_ns"] for rid, _, _ in r["queue_keys"])
    next_arrival = next(arrivals, inf)
    withdrawn = defaultdict(dict)
    for item in r["withdrawals"]:
        withdrawn[item["step"]][item["id"]] = item

    running, chunks = {}, set()
    outputs, admissions = Counter(), Counter()
    free_before = cfg["pages"]
    waiting = executed = 0
    for t, step in enumerate(r["steps"], 1):
        start, end = step["start_ns"], step["end_ns"]
        grants, victims = step["grants"], step["victims"]
        _require(t == step["step"] and (end > start if grants else end == start and victims),
                 f"invalid logical step {t}")
        while next_arrival <= start:
            waiting += 1
            next_arrival = next(arrivals, inf)
        decode = len(running) > len(chunks)
        undo = withdrawn.pop(t, {})
        _require(undo.keys() <= set(victims), f"unmatched withdrawal at step {t}")
        witness = None
        failed = False
        if victims:
            # Check against the state before removing victims or delivering
            # grants. A withdrawn running allocation still stamps a prefill.
            for rid in undo:
                if rid in chunks:
                    witness = dict(kind="withdrawal", id=rid, tokens=undo[rid]["tokens"])
                    break
            if (not witness and victims[-1] in chunks
                    and not any(rid in chunks for rid, _ in grants)):
                failed, failure = _last_chunk(step, free_before, running, undo, cfg)
            for rid in victims:
                del running[rid]
                chunks.discard(rid)
            waiting += len(victims)

        for rid, k in grants:
            row = rows[rid]
            n = len(inputs[rid]["prompt_ids"]) + outputs[rid]
            if rid in running:
                c = running[rid]
                if rid in chunks and not witness:
                    witness = dict(kind="running_chunk", id=rid, gap=n-c, tokens=k)
            else:
                _require(not victims and admissions[rid] < len(row["admission_hits"]),
                         f"unexpected admission at step {t}")
                at, c = row["admission_hits"][admissions[rid]]
                _require(at == start, f"admission time differs at step {t}")
                admissions[rid] += 1
                waiting -= 1
                if n - c > 1 and not witness:
                    witness = dict(kind="admission", id=rid, hit=c, gap=n-c, tokens=k)
            _require(0 < k <= n - c, f"invalid grant at step {t}")
            running[rid] = c + k
            if c + k < n:
                chunks.add(rid)
            else:
                chunks.discard(rid)
                _require(outputs[rid] < len(row["token_ns"])
                         and row["token_ns"][outputs[rid]] == end,
                         f"output time differs at step {t}")
                outputs[rid] += 1
                if outputs[rid] == len(row["output_ids"]):
                    del running[rid]
        _require(waiting >= 0, f"negative waiting count at step {t}")
        paid = bool(grants)
        executed += paid
        prefill = witness is not None
        active = prefill or failed
        if failed is not False:
            witness = failure
        yield t, start, decode, bool(waiting), bool(victims), paid, prefill, active, witness
        free_before = step["free_after_finish"]

    _require(not withdrawn and not running and not waiting and next_arrival == inf
             and executed == r["counters"]["executed_steps"]
             and all(admissions[i] == len(row["admission_hits"])
                     and outputs[i] == len(row["output_ids"]) for i, row in rows.items()),
             "incomplete drain or counters")


def _bound(value):
    return None if value == inf else value


def _intervals(may, must):
    """Merge strictly descending threshold changes. p and q are first hits."""
    i = j = 0
    p = q = None
    upper = inf
    result = []
    while i < len(may) or j < len(must):
        a = may[i][0] if i < len(may) else 0
        b = must[j][0] if j < len(must) else 0
        h = max(a, b)
        if a == h:
            p = may[i][1]
            i += 1
        if b == h:
            q = must[j][1]
            j += 1
        result.append(dict(lo=h + 1, hi=_bound(upper),
                           status="different" if q is not None else "unknown",
                           step=p if q is None or p == q else None, step_lo=p, step_hi=q))
        upper = h
    result.append(dict(lo=1, hi=_bound(upper), status="equal",
                       step=None, step_lo=None, step_hi=None))
    return result[::-1]


def analyze(case, reference):
    """Produce a JSON-compatible partition of all positive integer intervals."""
    fingerprint = _digest(case)
    report = dict(case_sha256=fingerprint, baseline_commit=TARGET, target_commit=TARGET,
                  condition="a772dcc2 cold interval-1 audit, varying only the local interval")
    E, L, B = 0, None, 0
    safe = possible = inf
    may, must, blockers = [], [], []
    first = None
    try:
        cfg = _qualify(case, reference, fingerprint)
        for t, start, D, W, V, G, P, A, witness in _facts(case, reference, cfg):
            g = inf if L is None else E + 1 - L
            h = max(B, g) if D else inf
            if A is not False and (h < safe or (A and h < possible)):
                event = dict(step=t, start_ns=start, D=D, W=W, V=V, G=G, P=P, A=A,
                             E=E, L=L, B=_bound(B), g=_bound(g), h=h, witness=witness)
                blockers.append(event)
                if h < safe:
                    may.append((h, t))
                    safe = h
                    if A is None and first is None:
                        first = event
                if A and h < possible:
                    must.append((h, t))
                    possible = h
            if not V:
                B = h if W else 0
            E += G
            if P:
                L = E
    except (KeyError, _Ineligible) as error:
        reason = f"missing audit field or request {error}" if isinstance(error, KeyError) else str(error)
        unknown = dict(lo=1, hi=None, status="unknown", step=None, step_lo=None, step_hi=None)
        return dict(report, eligible=False, reason=reason, intervals=[unknown],
                    blockers=[], first_uncertainty=dict(step=None, reason=reason))
    return dict(report, eligible=True, logical_steps=len(reference["steps"]),
                executed_steps=E, U_safe=_bound(safe), U_possible=_bound(possible),
                intervals=_intervals(may, must), blockers=blockers, first_uncertainty=first)


def predict(report, I):
    """Return the closed interval containing I, including status and step."""
    if type(I) is not int or I < 1:
        raise ValueError("expected a positive integer interval")
    return next(dict(item) for item in report["intervals"]
                if item["lo"] <= I and (item["hi"] is None or I <= item["hi"]))
