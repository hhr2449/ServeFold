"""Separate next-window diagnostic. Never recalibrate thresholds or change a recommendation."""
import argparse
from fractions import Fraction
from pathlib import Path
from bench import load, metrics, save, sha, simulate, table
from grids import GRID, PRIMARY, DELTA, MASTER
from select_views import feasible, full, report, same, select


def diagnose(out, transfer, workers, extend):
    plan = load(out/"validation_plan.json")
    target = plan["target"]
    threshold = target["limits_ns"]
    frozen = load(out/"extended/frozen.json")
    path = out/"posthoc"
    if (not (out/"validation.csv").exists() or sha(transfer) != plan["transfer_sha256"]
            or frozen["target"] != target):
        raise ValueError("complete frozen validation before post-hoc analysis")
    if not extend:
        simulate(path, "search", transfer, "--workers", workers, "--grid", GRID, "--subset", "primary")
    rows = full(path, PRIMARY, plan["transfer_sha256"])
    dev = full(out/"primary", PRIMARY, target["input_sha256"])
    for r in metrics(out/"analysis/transfer/auto"):
        same(rows[r["ordinal"]], r)
    configs = PRIMARY
    if extend:
        path = out/"posthoc_delta"
        if load(extend) != DELTA:
            raise ValueError("wrong incremental grid")
        simulate(path, "search", transfer, "--workers", workers, "--grid", extend)
        rows.update(full(path, DELTA, plan["transfer_sha256"]))
        dev.update(full(out/"delta", DELTA, target["input_sha256"]))
        configs = MASTER
    joint = [c for c in configs if feasible(dev[c["ordinal"]], threshold)]
    n, best = select(rows, configs, threshold)
    both, common = select(rows, joint, threshold)
    def score(r):
        return max(Fraction(r[k], v) for k, v in threshold.items())
    near = min(rows.values(), key=lambda r:(score(r), r["ordinal"]))
    save(path/"diagnosis.json", dict(target=target, next_feasible=n, joint_feasible=both,
        best=report(best) if best else None, common=report(common) if common else None,
        nearest=report(near), nearest_factor=float(score(near)),
        marginal_min={k:report(min(rows.values(),key=lambda r:(r[k], r["ordinal"]))) for k in threshold},
        marginal_feasible={k:sum(r[k] <= v for r in rows.values()) for k,v in threshold.items()}))
    summary = []
    for pages in sorted({r["pages"] for r in rows.values()}):
        items = [r for r in rows.values() if r["pages"] == pages]
        summary.append(dict(pages=pages, n=len(items), valid=sum(feasible(r,threshold) for r in items),
            min_p90_ns=min(r["p90_ttft_ns"] for r in items), min_drain_ns=min(r["drain_ns"] for r in items),
            zero_preempt=sum(r["preempt"] == 0 for r in items),
            min_over_limit_factor=float(min(map(score, items)))))
    table(path/"per_capacity.csv", summary)
    print((path/"per_capacity.csv").read_text())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--transfer", type=Path, required=True)
    p.add_argument("--workers", type=int, required=True)
    p.add_argument("--extend", type=Path, help="After the primary diagnostic, add pilot/delta.json")
    diagnose(**vars(p.parse_args()))
