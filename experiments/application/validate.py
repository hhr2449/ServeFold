"""Replay preselected boundaries against R and evaluate fixed choices on the next window."""
import argparse
import csv
from pathlib import Path

from bench import load, metrics, save, sha, simulate, table
from select_views import feasible, full, report, same


def details(path, ref, i, r):
    expected = ("id", "send", "admit", "first", "finish", "hit", "preempt", "computed")
    file = f"requests_{i}.csv"
    queue, first, end, service = [], [], [], []
    hit = preempt = computed = 0
    with (path/file).open() as a, (ref/file).open() as b:
        x, y = csv.reader(a), csv.reader(b)
        if tuple(next(x)) != expected or tuple(next(y)) != expected:
            raise ValueError("request schema")
        for j, (f, g) in enumerate(zip(x, y, strict=True)):
            if f != g:
                raise ValueError(f"first unequal output {path} ordinal={i} row={j}: auto {f}, R {g}")
            rid, send, admit, t, done, h, p, n = map(int, f)
            if rid != j or not send <= admit <= t <= done:
                raise ValueError(f"request {j} in {path}")
            queue.append(admit-send)
            first.append(t-send)
            service.append(t-admit)
            end.append(done)
            hit += h
            preempt += p
            computed += n
    def p90(v):
        return sorted(v)[(9*len(v)-1)//10]
    if (len(first), p90(first), max(end), hit, preempt, computed) != (
            r["n"], r["p90_ttft_ns"], r["last_finish_ns"], r["hit"], r["preempt"], r["computed"]):
        raise ValueError(f"request summary mismatch at {i}")
    return dict(fields=len(expected), rows=len(first), request_sha256=sha(path/file),
                p90_queue_ns=p90(queue), p90_first_from_admit_ns=p90(service))


def check(out, transfer):
    digest = sha(transfer)
    frozen = load(out / "extended/frozen.json")
    target = frozen["target"]
    bounds = target["limits_ns"]
    current = load(out/"target.json")
    if target != current or load(out/"analysis/frozen.json")["target"] != current:
        raise ValueError("changed calibration")
    save(out/"validation_plan.json", dict(transfer_sha256=digest, target=target,
         validation=[sha(out/d/g) for d in ("analysis","extended") for g in ("validate.json","transfer.json")]))
    dev = {r["ordinal"]: r for part in ("primary", "delta") for r in metrics(out / part)}
    records = []
    for window, trace, h, grid in [("dev", out/"input/qwen_10000.kvt", target["input_sha256"], "validate.json"),
                                  ("transfer", transfer, digest, "transfer.json")]:
        for part in ("analysis", "extended"):
            manifest = out/part/grid
            config = load(manifest)
            if not config:
                continue
            root = out/part/window
            root.mkdir()
            args = ("--grid", manifest, "--workers", 1, "--requests")
            actual, ref = root/"auto", root/"reference"
            simulate(actual, "search", trace, *args)
            simulate(ref, "search", trace, *args, "--engine", "reference")
            result = full(actual, config, h)
            reference = full(ref, config, h)
            for i, r in sorted(result.items()):
                same(r, reference[i])
                if window == "dev":
                    same(r, dev[i])
                fields = details(actual, ref, i, r)
                records.append(dict(window=window, views="+".join(k for k,v in frozen["winners"].items()
                    if v["ordinal"]==i), **report(r), pass_both=int(feasible(r,bounds)),
                    ttft_delta_ns=r["p90_ttft_ns"]-bounds["p90_ttft_ns"],
                    drain_delta_ns=r["drain_ns"]-bounds["drain_ns"], **fields))
            table(out/"validation.csv", records)
    print((out/"validation.csv").read_text())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--transfer", type=Path, required=True)
    check(**vars(p.parse_args()))
