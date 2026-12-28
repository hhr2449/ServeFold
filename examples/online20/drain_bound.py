"""Reject an impossible drain limit before scheduling a fixed-stage workload."""
import argparse
import csv
import json
from pathlib import Path

STAGE_NS = 5_000_000


def certificate(rows, limit_ns):
    """Assume ordered, complete requests with one output per 5 ms stage at most."""
    last = -1
    witness = None
    for i, row in enumerate(rows):
        t, d = int(row["arrival_ns"]), int(row["output_length"])
        if t < 0 or t < last or d < 1:
            raise ValueError(f"row {i}: expected ordered nonnegative arrivals and positive outputs")
        last = t
        earliest = t + d * STAGE_NS
        if witness is None or earliest > witness["earliest_finish_ns"]:
            witness = dict(id=i, arrival_ns=t, outputs=d, earliest_finish_ns=earliest)
    if witness is None:
        raise ValueError("empty window")
    bound = witness["earliest_finish_ns"] - last
    return dict(requests=i+1, stage_ns=STAGE_NS, last_arrival_ns=last,
                witness=witness, lower_bound_ns=bound, limit_ns=limit_ns,
                verdict="infeasible" if bound > limit_ns else "undetermined")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("trace", type=Path, help="trace.csv from servefold ingest, all requests must complete")
    p.add_argument("--drain-ns", type=int, required=True, help="inclusive last finish minus last arrival")
    a = p.parse_args()
    if a.drain_ns < 0:
        p.error("drain must be nonnegative")
    with a.trace.open(encoding="utf-8", newline="") as f:
        print(json.dumps(certificate(csv.DictReader(f), a.drain_ns), indent=2))
