"""Audit a finite candidate list from per-request evidence. No engine is required."""
import argparse
from fractions import Fraction
import hashlib
import json
from pathlib import Path


def integer(value, key, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{key} must be an integer >= {minimum}")
    return value


def ratio(value):
    return [value.numerator, value.denominator]


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def check_rows(n, measurement, limits):
    # The declared attempts, including cancelled and missing rows, own the denominator.
    seen = set()
    good, failed, late = [], [], []
    output = 0
    firsts = []
    for row in measurement["rows"]:
        i = integer(row["id"], "request id")
        if i >= n or i in seen:
            raise ValueError(f"invalid or duplicate request id {i}")
        seen.add(i)
        if row["status"] != "ok":
            failed.append(i)
            continue
        first = integer(row["ttft_ns"], "ttft_ns")
        end = integer(row["e2e_ns"], "e2e_ns", first)
        tokens = integer(row["tokens"], "tokens", 1)
        firsts.append(first)
        output += tokens
        miss = (("ttft" in limits and first > limits["ttft"])
                or ("e2e" in limits and end > limits["e2e"])
                or ("tpot" in limits and end - first > limits["tpot"] * (tokens - 1)))
        (late if miss else good).append(i)
    p95 = None
    if len(firsts) == n:
        firsts.sort()
        pos, part = divmod(95 * (n - 1), 100)
        p95 = Fraction(firsts[pos] * (100 - part) + firsts[min(n - 1, pos + 1)] * part, 100)
    return dict(good=len(good), failed=sorted(failed), late=sorted(late),
                missing=sorted(set(range(n)) - seen), output_tokens=output,
                ttft95_ns=ratio(p95) if p95 is not None else None)


def audit(config):
    """Return measured winners, unresolved legal points and an order-aware spend ledger."""
    objective = config["objective"]
    if objective not in ("max_axis", "goodput", "min_cost", "min_device_ns"):
        raise ValueError("unknown objective")
    limits = config.get("limits_ns", {})
    if set(limits) - {"ttft", "e2e", "tpot", "ttft95"}:
        raise ValueError("unknown latency constraint")
    for name, limit in limits.items():
        integer(limit, name)
    percent = integer(config["percent"], "percent", 1)
    if percent > 100:
        raise ValueError("percent exceeds 100")
    cap = integer(config["cap"], "cap", 1)
    budget = config.get("budget_ns")
    if budget is not None:
        integer(budget, "budget_ns")
    candidates = {}
    for option in config["candidates"]:
        name = option["id"]
        if not isinstance(name, str) or not name or name in candidates:
            raise ValueError("candidate IDs must be unique nonempty strings")
        n = integer(option["requests"], "requests", 1)
        conc = integer(option["concurrency"], "concurrency", 1)
        axis = integer(option["axis"], "axis")
        reasons = []
        if conc > cap:
            reasons.append("over_cap")
        if conc > n:
            reasons.append("over_requests")
        candidates[name] = dict(id=name, requests=n, concurrency=conc, axis=axis,
                                required=(n * percent + 99) // 100, reasons=reasons)
    if not candidates:
        raise ValueError("empty candidate list")
    spent = 0
    accepted = {}
    measured = set()
    for measurement in config["observations"]:
        name = measurement["id"]
        if name not in candidates or name in measured:
            raise ValueError(f"unknown or duplicate observation {name}")
        measured.add(name)
        c = candidates[name]
        span = integer(measurement["span_ns"], "span_ns", 1)
        spent += integer(measurement.get("search_ns", span), "search_ns")
        c.update(span_ns=span, cumulative_ns=spent, observation_sha256=fingerprint(measurement))
        reasons = c["reasons"]
        if budget is not None and spent > budget:
            reasons.append("after_budget")
            continue
        c.update(check_rows(c["requests"], measurement, limits))
        if c["missing"]:
            reasons.append("missing_rows")
        if c["good"] < c["required"]:
            reasons.append("below_target")
        if "ttft95" in limits:
            q = c["ttft95_ns"]
            if q is None:
                reasons.append("missing_percentile")
            elif q[0] > limits["ttft95"] * q[1]:
                reasons.append("ttft95_exceeded")
        if objective == "max_axis":
            value = Fraction(c["axis"])
        elif objective == "goodput":
            value = Fraction(c["good"] * 10**9, span)
        else:
            world = measurement.get("world_size")
            if world is None:
                reasons.append("missing_world_size")
                continue
            c["world_size"] = integer(world, "world_size", 1)
            c["device_ns"] = world * span
            if objective == "min_device_ns":
                value = Fraction(c["device_ns"])
            else:
                rate = integer(config["hourly_micros"], "hourly_micros")
                duration = integer(measurement.get("billing_ns", span), "billing_ns", 1)
                if duration > span:
                    raise ValueError("billing_ns exceeds span_ns")
                c["billing_ns"] = duration
                if not c["output_tokens"]:
                    reasons.append("empty_output")
                    continue
                value = Fraction(rate * world * duration, 3600 * 10**9 * c["output_tokens"])
        c["value"] = ratio(value)
        if not reasons:
            accepted[name] = value
    unknown = []
    for name, c in candidates.items():
        r = c["reasons"]
        if name not in measured:
            r.append("unmeasured")
        if "over_cap" in r or "over_requests" in r:
            c["status"] = "illegal"
        elif any(s in r for s in ("missing_rows", "after_budget", "unmeasured")):
            c["status"] = "unknown"
        elif "below_target" in r or "ttft95_exceeded" in r:
            c["status"] = "failed"
        elif r:
            c["status"] = "unknown"
        else:
            c["status"] = "qualified"
        if c["status"] == "unknown":
            unknown.append(name)
    choose = min if objective.startswith("min_") else max
    best = choose(accepted.values(), default=None)
    winners = [name for name in candidates if accepted.get(name) == best] if best is not None else []
    verdict = ("partial" if winners else "insufficient") if unknown else (
        "tie" if len(winners) > 1 else "selected" if winners else "infeasible")
    return dict(problem=config["problem"], input_sha256=fingerprint(config), objective=objective,
                verdict=verdict, winners=winners, unknown=unknown, spent_ns=spent,
                candidates=list(candidates.values()))


def cli(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(argv)
    result = audit(json.loads(args.config.read_bytes()))
    with args.output.open("x", encoding="utf8") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    print(json.dumps({k: result[k] for k in ("verdict", "winners", "unknown", "spent_ns")}))


if __name__ == "__main__":
    cli()
