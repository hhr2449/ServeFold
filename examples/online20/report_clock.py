"""Inspect two requests around a reporting tick. Each run starts with empty workers."""
import csv
import json
from pathlib import Path
import sys

here = Path(__file__).resolve().parent
if not sys.flags.isolated:
    sys.path.insert(0, str(here.parents[1]/"python"))
import servefold


def main(out):
    out.mkdir(parents=True)
    trace = out/"pair.csv"
    trace.write_text("arrival_ns,input_length,output_length,prefix\n0,24,2,7\n4000000,24,2,7\n")
    cfg = dict(pool=dict(instances=2, batch=4, budget=64, pages=32),
               model="position", admission="grant", apc="on", policy=str(here/"capped.py"),
               parameters={"slack": 1}, period_ns=10_000_000, delay_ns=2_000_000)
    with (out/"clock.csv").open("w", newline="") as table:
        writer = csv.writer(table)
        writer.writerow(["origin_ns", "sample_ns", "worker0_pages", "selected", "hit_tokens",
                         "previous_first_ns", "send_ns", "admit_ns", "ttft_ns", "e2e_ns"])
        for origin in [7_999_999, 8_000_000, 9_999_999, 10_000_000, 10_000_001]:
            folder = out/str(origin)
            servefold.online(cfg | {"first_send_ns": origin}, trace, folder, views=True, events=True)
            with (folder/"requests.csv").open() as stream:
                rows = {int(r["id"]): r for r in csv.DictReader(stream)}
            _, current = map(json.loads, (folder/"views.jsonl").read_text().splitlines())
            workers = current[-1]
            r = rows[1]
            send = int(r["send"])
            writer.writerow([origin, current[4], workers[0][1], r["instance"], r["hit"],
                             rows[0]["first"], send, r["admit"], int(r["first"])-send, int(r["finish"])-send])
    print((out/"clock.csv").read_text(), end="")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
