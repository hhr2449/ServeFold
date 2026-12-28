"""Audit sealed per-request forecasts against an independent device capture."""
import argparse
import csv
import hashlib
import io
import json
import math
import re
from pathlib import Path


SCHEMA = "ServeFold.decision/1"
FIELDS = ["source", "case", "total_pages", "workload_sha256", "id", "attempt",
          "planned_ns", "first_ns", "finish_ns"]
OUTCOMES = ("right", "both_refuse", "false_refusal", "unsafe", "excess", "route")


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _spec(raw):
    cfg = json.loads(raw)
    if cfg["schema"] != SCHEMA:
        raise ValueError("unknown decision schema")
    t, e, budgets = cfg["ttft_ns"], cfg["e2e_ns"], cfg["budgets"]
    if any(type(n) is not int or n <= 0 for n in (t, e)):
        raise ValueError("positive integer deadlines required")
    if not budgets or any(type(n) is not int or n < 0 for n in budgets) or len(set(budgets)) != len(budgets):
        raise ValueError("expected distinct nonnegative page budgets")
    tasks, cases = {}, {}
    for group in cfg["tasks"]:
        task, ids, workload = group["task"], group["ids"], group["workload_sha256"]
        if not isinstance(task, str) or not task or task in tasks:
            raise ValueError(f"missing or duplicate task {task!r}")
        if (not isinstance(ids, list) or not ids or any(not isinstance(i, str) or not i for i in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError(f"{task} needs an explicit list of unique request IDs")
        if not re.fullmatch("[0-9a-f]{64}", workload) or not group["cases"]:
            raise ValueError(f"{task} needs a workload digest and candidates")
        tasks[task] = capacity = {}
        for entry in group["cases"]:
            name, pages = entry["case"], entry["total_pages"]
            if not isinstance(name, str) or not name or name in cases:
                raise ValueError(f"missing or duplicate case {name!r}")
            if type(pages) is not int or pages < 1:
                raise ValueError(f"invalid total_pages for {name}")
            capacity[name] = pages
            cases[name] = (task, pages, workload, ids)
    if not tasks:
        raise ValueError("empty decision plan")
    return cfg, tasks, cases


def _read(path, source, cases, digest):
    raw = Path(path).read_bytes()
    actual = _sha(raw)
    if digest is not None and digest != actual:
        raise ValueError(f"{source} SHA256 mismatch")
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    if next(reader, None) != FIELDS:
        raise ValueError(f"expected columns {','.join(FIELDS)}")
    rows = {name: {} for name in cases}
    for kind, name, pages, workload, i, attempt, start, first, finish in reader:
        if kind != source or name not in cases or attempt != "0":
            raise ValueError(f"unexpected source, case or attempt at {source} line {reader.line_num}")
        _, capacity, expected, _ = cases[name]
        if int(pages) != capacity or workload != expected:
            raise ValueError(f"{source} configuration or workload differs in {name}")
        if i in rows[name]:
            raise ValueError(f"duplicate {source} request {name}/{i}")
        start, first, finish = int(start), int(first), int(finish)
        if not 0 <= start <= first <= finish:
            raise ValueError(f"invalid {source} clock at {name}/{i}")
        rows[name][i] = (start, first - start, finish - start)
    arrivals = {}
    for name, (task, _, _, ids) in cases.items():
        diff = set(ids) ^ rows[name].keys()
        if diff:
            raise ValueError(f"{source} ID set differs in {name}, first difference {min(diff)!r}")
        for i in ids:
            start = rows[name][i][0]
            if arrivals.setdefault((task, i), start) != start:
                raise ValueError(f"inconsistent {source} arrival for {name}/{i}")
    return rows, arrivals, actual


def _metrics(rows, t, e, unit):
    rank = len(rows) - len(rows) // 10 - 1
    t90 = sorted(v[1] for v in rows.values())[rank]
    e90 = sorted(v[2] for v in rows.values())[rank]
    a, b = unit // t, unit // e
    joint = sorted(max(x * a, y * b) for _, x, y in rows.values())
    return dict(ttft90_ns=t90, e2e90_ns=e90, joint_pass=sum(x <= unit for x in joint),
                p90_ticks=max(t90 * a, e90 * b), joint_ticks=joint[rank])


def _curve(pages, data, rule, lo, hi):
    # Each candidate enters once. Keep every crossing, even if it changes only
    # the feasibility of a non-winning case that the other side selected.
    entries = sorted((data[name][rule + "_ticks"], n, data[name]["e2e90_ns"], pos, name)
                     for pos, (name, n) in enumerate(pages.items()))
    winners = {lo: None}
    best = None
    for bound, n, latency, pos, name in entries:
        if bound >= hi:
            break
        rank = (n, latency, pos, name)
        if best is None or rank < best:
            best = rank
        winners[max(lo, bound)] = best[-1]
    return winners


def _intervals(task, budget, rule, pages, predicted, observed, unit):
    lo, hi = unit // 2, 2 * unit
    eligible = {c: n for c, n in pages.items() if n <= budget}
    forecast = _curve(eligible, predicted, rule, lo, hi)
    truth = _curve(eligible, observed, rule, lo, hi)
    cuts = sorted(forecast.keys() | truth.keys() | {hi})
    pick = best = None
    bound = rule + "_ticks"
    for start, stop in zip(cuts, cuts[1:]):
        pick, best = forecast.get(start, pick), truth.get(start, best)
        extra = regret = None
        if pick == best:
            status = "right" if pick else "both_refuse"
        elif not pick:
            status = "false_refusal"
        elif observed[pick][bound] > start:
            status = "unsafe"
        elif pages[pick] > pages[best]:
            status = "excess"
            extra = pages[pick] - pages[best]
        else:
            status = "route"
            regret = observed[pick]["e2e90_ns"] - observed[best]["e2e90_ns"]
        yield dict(task=task, budget_pages=budget, rule=rule, pick=pick, best=best, status=status,
                   pick_pages=pages.get(pick), best_pages=pages.get(best),
                   extra_total_pages=extra, regret_ns=regret,
                   pick_predicted_ticks=predicted[pick][bound] if pick else None,
                   pick_actual_ticks=observed[pick][bound] if pick else None,
                   best_actual_ticks=observed[best][bound] if best else None,
                   start_ticks=start, stop_ticks=stop)


def _table(path, rows):
    it = iter(rows)
    first = next(it)
    with path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(first), lineterminator="\n")
        writer.writeheader()
        writer.writerow(first)
        writer.writerows(it)


def _paired(cases, predicted, observed, t, e):
    for name, (task, _, _, ids) in cases.items():
        for i in ids:
            start, pt, pe = predicted[name][i]
            _, ot, oe = observed[name][i]
            yield dict(task=task, case=name, id=i, attempt=0, planned_ns=start,
                       predicted_ttft_ns=pt, predicted_e2e_ns=pe, observed_ttft_ns=ot, observed_e2e_ns=oe,
                       predicted_ok=pt <= t and pe <= e, observed_ok=ot <= t and oe <= e)


def audit(manifest, predictions, observed, out):
    """Validate both cohorts against a sealed plan and write an audit to a new directory."""
    raw = Path(manifest).read_bytes()
    cfg, tasks, cases = _spec(raw)
    t, e = cfg["ttft_ns"], cfg["e2e_ns"]
    unit = math.lcm(t, e, 2)
    if not cfg["prediction_sha256"]:
        raise ValueError("missing prediction digest")
    p, starts, ph = _read(predictions, "predicted", cases, cfg["prediction_sha256"])
    pred = {c: _metrics(rows, t, e, unit) for c, rows in p.items()}
    o, actual, oh = _read(observed, "observed", cases, cfg.get("observed_sha256"))
    if starts != actual:
        key = next(k for k in starts if starts[k] != actual[k])
        raise ValueError(f"predicted and observed planned arrivals differ for {key}")
    obs = {c: _metrics(rows, t, e, unit) for c, rows in o.items()}
    out = Path(out)
    out.mkdir(parents=True)
    _table(out / "paired.csv", _paired(cases, p, o, t, e))
    _table(out / "cases.csv", (
        dict(task=task, case=c, total_pages=n, requests=len(ids),
             **{"predicted_" + k: v for k, v in pred[c].items()},
             **{"observed_" + k: v for k, v in obs[c].items()})
        for c, (task, n, _, ids) in cases.items()))
    slices, fixed, results = [], [], []
    for budget in cfg["budgets"]:
        for rule in ("p90", "joint"):
            counts, spans = dict.fromkeys(OUTCOMES, 0), dict.fromkeys(OUTCOMES, 0)
            for task, pages in tasks.items():
                for row in _intervals(task, budget, rule, pages, pred, obs, unit):
                    slices.append(row)
                    a, b = row["start_ticks"], row["stop_ticks"]
                    spans[row["status"]] += b - a
                    if a <= unit < b:
                        counts[row["status"]] += 1
                        fixed.append({k: v for k, v in row.items() if k not in ("start_ticks", "stop_ticks")})
            width = len(tasks) * (2 * unit - unit // 2)
            results.append(dict(budget_pages=budget, rule=rule, fixed_counts=counts, interval_ticks=spans,
                                interval_percent={k: round(100 * v / width, 5) for k, v in spans.items()}))
    _table(out / "choices.csv", fixed)
    _table(out / "intervals.csv", slices)
    summary = dict(schema=SCHEMA, manifest_sha256=_sha(raw), prediction_sha256=ph, observed_sha256=oh,
                   ttft_ns=t, e2e_ns=e, ticks_per_unit=unit, tasks=len(tasks), cases=len(cases),
                   pairs=sum(map(len, p.values())), results=results)
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def cli(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "predictions", "observed", "out"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args(argv)
    print(json.dumps(audit(**vars(args)), sort_keys=True))
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(cli(sys.argv[1:]))
