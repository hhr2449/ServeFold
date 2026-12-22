"""Measure the public scale windows, one cold command per cell, no request dumps."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "application"))
from bench import load, metrics, save, sha, simulate, table

SOURCES = {"azure": (8192, 32768, 2048, 1000000),
           "qwen": (8192, 32768, 2048, 172800),
           "free": (16384, 131072, 8192, 120165)}


def cells():
    for n in (10000, 100000):
        for source, (low, _, budget, _) in SOURCES.items():
            yield source, n, low, budget
    for source, (low, _, budget, n) in SOURCES.items():
        yield source, n, low, budget
    for source, (low, high, budget, largest) in SOURCES.items():
        for n in (10000, 100000, largest, 1000):
            yield source, n, high, budget
        yield source, 1000, low, budget


def replay(path, trace, pages, budget):
    timing = simulate(path, "run", trace, "--pages", pages, "--budget", budget,
                      "--batch", 64, "--chunk", 0, "--policy", "fcfs")
    r, = metrics(path)
    run = load(path / "run.json")
    return dict(wall_s=timing["wall_s"], cpu_s=timing["cpu_s"], **{
        k: run[k] for k in ("elapsed_s", "peak_rss_kib", "native_peak_kib", "preparation_s",
                            "index_s", "write_s")
    }, **{k: r[k] for k in ("n", "pages", "batch", "budget", "chunk", "policy", "apc",
        "input_sha256", "status", "done", "delivered", "mode", "initial_hits", "hit", "preempt",
        "redo_tokens", "computed", "p90_ttft_ns", "p90_e2e_ns", "finish_ns", "drain_ns",
        "steps", "iterations", "jump_steps", "fill_rounds", "parse_s", "prep_s", "init_s",
        "run_s", "kernel_cpu_s", "metrics_s", "output_s", "dropped", "failed")},
        selected=r.get("selected", r["mode"]), bytes=sum(f.stat().st_size for f in path.iterdir()))


def scale(inputs, out):
    out.mkdir(parents=True)
    windows = {w["file"]: w for name in SOURCES
               for w in load(inputs / (name + ".json"))["windows"]}
    save(out / "plan.json", dict(cells=list(cells()), engine="auto", apc="KVT1 header",
        output="summary", clock="synthetic-position-v11", workers=1,
        executable=sha(Path("bin/servefold")), windows=windows))
    records = []
    for source, n, pages, budget in cells():
        label = f"{source}_{n}"
        trace = inputs / (label + ".kvt")
        w = windows[trace.name]
        r = replay(out / f"{label}_{pages}", trace, pages, budget)
        if (r["input_sha256"], r["status"], r["done"], r["delivered"]) != (
                w["sha256"], "complete", n, w["output"]):
            raise ValueError(label)
        if source == "azure" and (r["apc"], r["mode"], r["hit"]) != (0, 0, 0):
            raise ValueError("Azure requires uncached native mode 0")
        records.append(dict(source=source, prompt=w["prompt"], prompt_pages=w["prompt_pages"], **r))
        table(out / "scale.csv", records)


def contrast(inputs, out, ideal):
    """Compare measured finite capacities with an online no-eviction run."""
    stats = load(ideal)
    pages = stats["conservative_pool_pages"]
    n, total = stats["n"], stats["full_prompt_blocks"]
    window = load(inputs / "qwen.json")["windows"][-1]
    if (n, total, stats["repeat"]) != (window["n"], window["prompt_pages"],
                                      window["shared_page_uses"] - window["ids"]):
        raise ValueError("ideal and KVT1 disagree")
    bound = replay(out / "qwen_no_eviction", inputs / f"qwen_{n}.kvt", pages, 2048)
    if bound["dropped"] or bound["preempt"] or bound["failed"]:
        raise ValueError("insufficient pool")
    rows = []
    for r in [bound] + [metrics(out / f"qwen_{n}_{cap}")[0] for cap in SOURCES["qwen"][:2]]:
        if r["input_sha256"] != window["sha256"] or r["done"] != n or r["initial_hits"] % 16:
            raise ValueError("incompatible replay")
        hits = r["initial_hits"] // 16
        rows.append(dict(requests=n, pages=r["pages"], full=total, ideal=stats["repeat"],
            eligible=stats["eligible"], online=hits, fraction=hits/total, loss=stats["repeat"]-hits,
            gap_to_no_eviction=bound["initial_hits"]//16-hits, reentry=(r["hit"]-r["initial_hits"])//16,
            preempt=r["preempt"], dropped=r["dropped"], redo_tokens=r["redo_tokens"]))
    table(out / "prefix_comparison.csv", rows)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("inputs", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--contrast", type=Path, help="After scale, pass ideal.json to run the E6 contrast only")
    a = p.parse_args()
    if a.contrast:
        contrast(a.inputs, a.out, a.contrast)
    else:
        scale(a.inputs, a.out)
