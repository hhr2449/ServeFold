"""Freeze pilot IDs, compare identical outputs, then forecast remaining work."""
import argparse
import os
from pathlib import Path
import shutil
from bench import load, metrics, save, sha, simulate
from grids import freeze


def pilot(trace, out, workers):
    freeze(out)
    scores = {}
    for count in (1, workers):
        path = out / f"workers_{count}"
        cost = simulate(path, "search", trace, "--grid", out/"pilot.json", "--workers", count)
        run = load(path / "run.json")
        rows = metrics(path)
        if run["states"] != {"complete": 16} or any(r["done"] != 10000 for r in rows):
            raise ValueError("incomplete pilot")
        keys = ("done", "p90_ttft_ns", "p90_e2e_ns", "finish_ns", "drain_ns", "initial_hits",
                "hit", "computed", "preempt", "redo_tokens", "steps", "mode", "selected")
        summary = {r["ordinal"]: [r.get(k) for k in keys] for r in rows}
        if count == 1:
            expected = summary
            mem = int(next(s.split()[1] for s in Path("/proc/meminfo").read_text().splitlines()
                           if s.startswith("MemAvailable:")))
            if workers > len(os.sched_getaffinity(0)) or workers * run["peak_rss_kib"] > .75 * mem:
                raise ValueError("reduce workers")
        elif summary != expected:
            raise ValueError("pilot differs by concurrency")
        rate = 16 / cost["wall_s"]
        scores[count] = dict(rate=rate, cpu_s=cost["cpu_s"], wall_s=cost["wall_s"],
            peak_rss_kib=run["peak_rss_kib"], native_peak_kib=run["native_peak_kib"],
            bytes=sum(f.stat().st_size for f in path.iterdir()),
            slowest_s=max(r["run_s"] for r in rows), slowest_id=max(rows,key=lambda r:r["run_s"])["ordinal"],
            forecast_primary_s=1.5*1280/rate, forecast_delta_s=1.5*8960/rate)
    save(out / "forecast.json", dict(scores=scores, trace=sha(trace), disk_free=shutil.disk_usage(out).free))
    print(scores)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("trace", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--workers", type=int, required=True)
    pilot(**vars(p.parse_args()))
