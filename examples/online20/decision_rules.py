"""Rescore the aggregate Qwen table distributed with the research report. No simulation."""
import argparse
import csv
from hashlib import sha256
from itertools import product
import json
from pathlib import Path

WINDOWS = ("dev", "transfer1", "transfer2", "transfer3")
POLICIES = ("round-robin", "least", "affinity", "capped")
BANDS = {"strict": (125,2500), "main": (250,5000), "loose": (500,10000)}
GRID = list(product((2,4,8), POLICIES))
FIXED = [(4,p) for p in POLICIES]


def scan(path):
    data = {}
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            band = row["band"]
            key = row["mode"], band, row["window"], (int(row["replicas"]),row["policy"])
            n, t, e, both, missed = (int(row[k]) for k in
                ("requests","ttft_good","e2e_good","joint","both_missed"))
            if key in data or (int(row["ttft_ms"]),int(row["e2e_ms"])) != BANDS[band]:
                raise ValueError(f"duplicate or inconsistent threshold at {key}")
            if (n != 4096 or not 0 <= both <= min(t,e) <= max(t,e) <= n or
                    missed < 0 or both != t+e-n+missed):
                raise ValueError(f"inconsistent counts at {key}")
            data[key] = dict(joint=both, separate=min(t,e), p90=int(row["p90_e2e_ns"]))
    expected = set(product(["cold"],BANDS,WINDOWS,GRID)) | set(product(["stream"],["main"],WINDOWS,FIXED))
    if set(data) != expected:
        raise ValueError("expected complete cold grid and main-band four-replica history")
    return data


def evaluate(data, percent=95):
    need = (4096*percent+99)//100

    def choose(mode, band, windows, rule, grid):
        scores = {}
        for m, policy in grid:
            records = [data[mode,band,w,(m,policy)] for w in windows]
            if min(r[rule] for r in records) >= need:
                scores[f"{m}/{policy}"] = dict(replicas=m, worst_ns=max(r["p90"] for r in records),
                                               min_joint=min(r["joint"] for r in records))
        best = min(((r["replicas"],r["worst_ns"]) for r in scores.values()), default=None)
        ties = [k for k,r in scores.items() if (r["replicas"],r["worst_ns"]) == best]
        return dict(eligible=len(scores), selected=ties[0] if ties else None, ties=ties, scores=scores)

    def compare(band, windows):
        return {rule:choose("cold",band,windows,rule,GRID) for rule in ("joint","separate")}

    single = {}
    changed = []
    for w, band in product(WINDOWS,BANDS):
        pair = compare(band,[w])
        key = f"{w}/{band}"
        single[key] = pair
        x, y = pair["separate"]["selected"], pair["joint"]["selected"]
        if x != y:
            changed.append(dict(problem=key, separate=x, joint=y,
                                achieved_joint=pair["separate"]["scores"][x]["min_joint"]))
    false_pass = {b:sum(v["joint"] < need <= v["separate"] for (mode,band,w,c),v in data.items()
                        if mode=="cold" and band==b) for b in BANDS}
    robust = {b:compare(b,WINDOWS) for b in BANDS}
    history = {k:choose(k,"main",WINDOWS,"joint",FIXED) for k in ("cold","stream")}
    history["status_changes"] = sum((data["cold","main",w,c]["joint"]>=need) !=
                                    (data["stream","main",w,c]["joint"]>=need)
                                    for w,c in product(WINDOWS,FIXED))
    return dict(required_percent=percent, minimum=need, separate_only=false_pass, changed=changed,
                single=single, all_windows=robust, fixed_four=history)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("table",type=Path)
    p.add_argument("out",type=Path)
    p.add_argument("--percent",type=int,default=95)
    a = p.parse_args()
    if not 1 <= a.percent <= 100:
        p.error("percent must be between 1 and 100")
    result = evaluate(scan(a.table),a.percent)
    result["table_sha256"] = sha256(a.table.read_bytes()).hexdigest()
    with a.out.open("x") as dest:
        json.dump(result,dest,indent=2)
        dest.write("\n")
    print("Minimum",result["minimum"],"of 4096")
    print("Separate only",result["separate_only"])
    print("Single-window changes",len(result["changed"]),"of",len(result["single"]))
    for row in result["changed"]:
        print(row["problem"],row["separate"],"->",row["joint"],"joint count",row["achieved_joint"])
    for label,pair in result["all_windows"].items():
        print("All windows",label,[(rule,s["selected"],s["eligible"]) for rule,s in pair.items()])
    h = result["fixed_four"]
    print("Four replicas",h["cold"]["selected"],"->",h["stream"]["selected"],
          "feasibility changes",h["status_changes"])


if __name__ == "__main__":
    main()
