"""No-eviction intervention for both Qwen windows, independent of capacity selection."""
import argparse
import csv
from pathlib import Path
import sys

from audit import read
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "application"))
from bench import metrics, save, simulate, table


def run(inputs, out):
    out.mkdir(parents=True)
    rows = []
    for name in ("development", "transfer"):
        path = inputs / name / "qwen_10000.kvt"
        trace = list(read(path))
        bound = sum((p+d+14)//16 for _, _, p, d, _ in trace)
        owners = {}
        blocks = []
        total = 0
        for i, (_, _, p, d, runs) in enumerate(trace):
            prior = []
            for k, length in runs:
                owner = owners.setdefault(k, i)
                if owner < i:
                    prior.extend([owner]*length)
            blocks.append(prior[:(p-1)//16])
            total += p//16
        grid = out / f"{name}.json"
        save(grid, [dict(ordinal=c, pages=bound, budget=2048, batch=64, chunk=c, policy="fcfs")
                    for c in (0,64)])
        simulate(out/name, "search", path, "--grid", grid, "--requests", "--workers", 1)
        for r in metrics(out / name):
            if r["preempt"] or r["dropped"] or r["failed"] or r["done"] != len(trace):
                raise ValueError("pool interference")
            chunk = r["chunk"]
            with (out/name/f"requests_{chunk}.csv").open() as f:
                req = [{k:int(v) for k,v in row.items()} for row in csv.DictReader(f)]
            losses = []
            for i, q in enumerate(req):
                h = q["hit"]//16
                if h > len(blocks[i]):
                    raise ValueError((name, i, h))
                if h < len(blocks[i]):
                    first_owner = blocks[i][h]
                    producer = req[first_owner]
                    if not producer["admit"] <= q["admit"] < producer["first"]:
                        raise ValueError(f"cannot explain publication gap at {i}")
                    losses.append(dict(reader=i, producer=first_owner, eligible=len(blocks[i]),
                        online=h, missing=len(blocks[i])-h, producer_admit=producer["admit"],
                        producer_first=producer["first"], reader_admit=q["admit"]))
            eligible = sum(map(len,blocks))
            hits = r["initial_hits"]//16
            if eligible-hits != sum(row["missing"] for row in losses):
                raise ValueError("publication loss accounting")
            if losses:
                table(out / name / f"publication_gaps_{chunk}.csv", losses)
            rows.append(dict(window=name, pages=bound, chunk=chunk, full_prompt_blocks=total,
                eligible=eligible, online=hits, gap=eligible-hits, affected=len(losses),
                same_admit=sum(s["producer_admit"]==s["reader_admit"] for s in losses),
                **{k:r[k] for k in ("p90_ttft_ns","drain_ns","preempt","dropped","steps","computed")}))
    table(out/"contrast.csv", rows)
    print((out/"contrast.csv").read_text())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("inputs", type=Path)
    p.add_argument("--out", type=Path, required=True)
    run(**vars(p.parse_args()))
