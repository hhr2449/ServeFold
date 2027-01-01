"""How late can a serial D start its last two ready requests? Read an order24 receipt."""
import argparse
import csv
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from boundary24 import clocks
from device24 import fit
from order24 import run
from priced24 import require
from study24 import read


def limits(a, b, rows):
    """Absolute deadlines (first, last). Each request gets one complete historical D row."""
    af, ae = a
    bf, be = b
    first = max(r["first"] for r in rows)
    work = max(r["decoder"] for r in rows)
    later = max(r["decoder"] - r["first"] for r in rows)
    # The earliest and latest feasible B start over complete rows. Eliminate B
    # first, then optimize A with its paired first and completion cost intact.
    starts = [min(bf-r["first"], be-r["decoder"]) for r in rows]
    worst, best = min(starts), max(starts)
    all_rows = min(af-first, ae-work, worst-work)
    some_pair = max(min(af-r["first"], ae-r["decoder"], best-r["decoder"]) for r in rows)
    first_safe = min(af, ae-later, worst-later)
    return dict(slot_all_ns=all_rows, slot_any_ns=some_pair, first_safe_ns=first_safe,
                first_deadline_ns=af, first_alone_decides=(first_safe == af))


def tail(root, jobs, slo, records, at):
    with (root / "attempts.csv").open(encoding="utf8", newline="") as stream:
        ordered = sorted(csv.DictReader(stream), key=lambda r: int(r["decode_ns"]))
    require(len(ordered) == len(jobs) and all(int(r["finish_ns"]) >= 0 for r in ordered),
            "expected one completed dispatch per request")
    previous, a, b = ordered[-3:]
    t = int(previous["finish_ns"])
    require(t == int(a["decode_ns"]) and int(a["finish_ns"]) == int(b["decode_ns"]),
            "D not continuously busy at the final pair")
    def deadlines(r):
        start = int(r["arrival_ns"])
        return start + slo["ttft_ns"], start + slo["e2e_ns"]
    for r in ordered[:-2]:
        f, e = deadlines(r)
        require(int(r["first_ns"]) <= f and int(r["finish_ns"]) <= e, "an earlier user already missed")
    slot = t if at is None else at
    require(all(0 <= int(r["ready_ns"]) <= min(t, slot) for r in (a,b)),
            "both tail users must be ready by the earlier slot")
    z = limits(deadlines(a), deadlines(b), records)
    status = ("all" if slot <= z["slot_all_ns"] else
              "none" if slot > z["slot_any_ns"] else "unresolved")
    return dict(users=[jobs[int(r["id"])]["id"] for r in (a,b)], model_slot_ns=t,
                evaluated_slot_ns=slot, pass_over_pairs=status, **z)


def assess(config, samples, folder, at=None):
    path, root = Path(config), Path(folder)
    decision = run(path, root, verify=True)
    require(decision["status"] != "incomplete", "incomplete four-arm batch")
    bill = read(root/"pricing.json")
    raw = read(samples)
    require(fit(raw) == read(path.parent / bill["pricing"]["profile"]), "sample replay differs")
    records = list(clocks(bill, raw, 0))
    require(records, "need complete D records at the exact width, no interpolation")
    base = read(root/"batch/config.json")["base"]
    jobs = base["requests"]
    require(len(jobs) >= 3 and all(not j.keys() - {"id","p","d","keys","floor_ns"} for j in jobs),
            "expected at least three independent prompts without tools or deadlines per attempt")
    arms = {name: tail(root/"batch/arms"/name, jobs, base["slo"], records, at)
            for name in decision["arms"]}
    return dict(schema="ServeFold.tail24/1", source=decision["source"], measured_online=False,
                receipt_sha256=decision["receipt_sha256"], samples_digest=bill["samples_digest"],
                conditional_on="passing prefix, fixed arrivals, both ready, same order, serial D without gaps",
                records=len(records), pairs=len(records)**2, arms=arms)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("config", type=Path)
    p.add_argument("samples", type=Path)
    p.add_argument("folder", type=Path)
    p.add_argument("--slot-ns", type=int, help="replace D availability at the final pair, keeping prerequisites fixed")
    a = p.parse_args()
    try:
        print(json.dumps(assess(a.config, a.samples, a.folder, a.slot_ns), indent=2))
    except (ValueError, OSError, RuntimeError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
