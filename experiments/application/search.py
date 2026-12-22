"""Cold calibration, primary search, lookup, coarse baseline, ask and incremental grid."""
import argparse
from decimal import Decimal
from pathlib import Path
import time
from bench import children_cpu, command, load, metrics, save, sha, simulate
from grids import DEFAULT, GRID, MASTER, key


def arguments(limits):
    return ["--ttft-ms", Decimal(limits["p90_ttft_ns"])/10**6,
            "--drain-s", Decimal(limits["drain_ns"])/10**9]


def development(raw, pilot, out, workers):
    out.mkdir(parents=True)
    grid = ["--grid", GRID, "--workers", workers]
    prepare = Path(__file__).parents[1] / "workload/prepare.py"
    trace = out / "input/qwen_10000.kvt"
    record = load(pilot / "forecast.json")
    params = [arg for k, v in DEFAULT.items() for arg in ("--" + k, v)]
    start = time.monotonic()
    cpu = children_cpu() + time.process_time()
    command(out / "convert", ["python3", prepare, "development", raw, "--out", trace.parent])
    if sha(trace) != record["trace"]:
        raise ValueError("pilot trace mismatch")
    t = time.monotonic()
    simulate(out / "default", "run", trace, *params)
    r, = metrics(out / "default")
    if r["done"] != 10000 or r["status"] != "complete" or key(r) != key(DEFAULT):
        raise ValueError("calibration failed")
    baseline = {k: r[k] for k in ("p90_ttft_ns", "drain_ns")}
    limits = {k: (105*v+99)//100 for k, v in baseline.items()}
    save(out / "target.json", dict(default=DEFAULT, ordinal=next(c["ordinal"] for c in MASTER
        if key(c) == key(DEFAULT)), default_ns=baseline, limits_ns=limits, input_sha256=record["trace"],
        grid_sha256=sha(GRID), frozen_unix_ns=time.time_ns()))
    args = arguments(limits)
    simulate(out / "primary", "search", trace, *grid, "--subset", "primary")
    search_end = time.monotonic()
    command(out / "pick", ["./servefold", "pick", out / "primary/surface.csv", *args])
    end = time.monotonic()
    save(out / "workflow.json", dict(start_s=start, calibration_start_s=t, search_end_s=search_end,
        end_s=end, raw_to_surface_s=search_end-start, raw_to_decision_s=end-start,
        calibration_to_decision_s=end-t, cpu_s=children_cpu()+time.process_time()-cpu))
    simulate(out / "coarse", "search", trace, *grid, "--subset", "coarse")
    simulate(out / "ask", "ask", trace, *grid, "--subset", "primary", *args)
    # Same prepared table with tightened limits, charging only the lookup.
    command(out / "pick_default_limits", ["./servefold", "pick", out / "primary/surface.csv",
                                           *arguments(baseline)])
    print(load(out / "target.json"), load(out / "pick.stdout"), load(out / "workflow.json"))


def extend(pilot, out, workers):
    simulate(out / "delta", "search", out / "input/qwen_10000.kvt",
             "--grid", pilot/"delta.json", "--workers", workers)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--pilot", type=Path, required=True)
    p.add_argument("--workers", type=int, required=True)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--raw", type=Path, help="run primary from the pinned JSONL")
    mode.add_argument("--extend", action="store_true", help="evaluate only the additional 8960 cells")
    a = p.parse_args()
    if a.extend:
        extend(a.pilot, a.out, a.workers)
    else:
        development(a.raw, a.pilot, a.out, a.workers)
