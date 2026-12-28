"""Separate the reporting phase from inherited worker state on a real trace."""
import argparse
import csv
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
START = 168704
COUNT = 4096
POLICIES = ("round-robin", "least", "capped")


def read_window(path, start, shift):
    rows = {}
    with (path/"requests.csv").open(newline="") as f:
        for row in csv.DictReader(f):
            index = int(row["id"])-start
            if 0 <= index < COUNT:
                send = int(row["send"])
                rows[index] = (send+shift, int(row["instance"]), int(row["first"])-send,
                               int(row["finish"])-send, int(row["hit"]))
    if len(rows) != COUNT:
        raise ValueError(f"missing IDs in {path}")
    return [rows[i] for i in range(COUNT)]


def score(paths, offset):
    result = {}
    rr = read_window(paths["zero"]["round-robin"], 0, offset)
    arrivals = [r[0] for r in rr]
    for phase, arms in paths.items():
        values = {}
        for name in POLICIES:
            rows = rr if (phase,name)==("zero","round-robin") else read_window(
                arms[name], START if phase=="history" else 0, offset if phase=="zero" else 0)
            times = [r[0] for r in rows]
            if times != arrivals:
                raise ValueError(f"{phase}/{name}: arrival times differ")
            if phase == "aligned" and name == "round-robin" and rows != rr:
                raise ValueError("round robin changed with the cold sampling phase")
            values[name] = dict(p90_e2e_ns=sorted(r[3] for r in rows)[(9*COUNT-1)//10],
                                joint=sum(r[2]<=250000000 and r[3]<=5000000000 for r in rows),
                                hit_tokens=sum(r[4] for r in rows))
        values["least_minus_capped_ns"] = values["least"]["p90_e2e_ns"]-values["capped"]["p90_e2e_ns"]
        result[phase] = values
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path, help="complete Qwen Bailian B page-16 JSONL")
    p.add_argument("out", type=Path)
    p.add_argument("--history", action="store_true", help="also run all 172800 requests per policy")
    a = p.parse_args()
    if not sys.flags.isolated:
        sys.path.insert(0, str(HERE.parents[1]/"python"))
    import servefold
    a.out.mkdir(parents=True)
    window = servefold.ingest(a.source, a.out/"window", format="qwen-b", start=START, limit=COUNT)
    origin = servefold.ingest(a.source, a.out/"origin", format="qwen-b", limit=None if a.history else 1)
    offset = window["origin_ns"]-origin["origin_ns"]
    plan = json.loads((HERE/"qwen-study.json").read_text())
    cases = {case["name"]:case for case in plan["cases"]}
    paths = {}
    phases = ["zero","aligned"]
    if a.history:
        phases.append("history")
    for phase in phases:
        paths[phase] = {}
        trace = a.out/("origin" if phase=="history" else "window")/"trace.csv"
        for name in POLICIES:
            config = dict(plan["common"], seed=plan["seed"], first_send_ns=offset if phase=="aligned" else 0)
            case = cases[name]
            if "policy" in case:
                config.update(policy=str(HERE/case["policy"]), parameters=case["parameters"])
            else:
                config.update(route=case["route"])
            folder = a.out/(phase+"-"+name)
            servefold.online(config, trace=trace, out=folder)
            paths[phase][name] = folder
    report = dict(source_sha256=window["source_sha256"], start=START, count=COUNT,
                  offset_ns=offset, phases=score(paths,offset))
    summary = json.dumps(report,indent=2)
    (a.out/"report.json").write_text(summary+"\n")
    print(summary)


if __name__ == "__main__":
    main()
