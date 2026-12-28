"""Check indexed diffs on platform_online.py outputs and unaligned graph completions."""
import csv
import json
from pathlib import Path
import sqlite3
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "python"))
from compare20 import compare, intervention, request_detail

source, out = (Path(x).resolve() for x in sys.argv[1:])
out.mkdir()
same = compare(source/"least", source/"same", out/"same", ttft_ms="6.5")
assert same["effect"] == {"unchanged": 7} and same["first_dispatch_change"] is None
assert same["intervention"]["verified"] and same["intervention"]["later_proposals_changed"] == 0
assert same["event_comparison"]["status"] == "equal"
# A same-worker control must preserve observations through the last dispatch.
# Exercise the existing index in memory without rerunning the simulation.
meta = [json.loads((source/name/"run.json").read_bytes()) for name in ("least","same")]
original = sqlite3.connect((out/"same/evidence.sqlite").as_uri()+"?mode=ro", uri=True)
memory = sqlite3.connect(":memory:")
memory.row_factory = sqlite3.Row
original.backup(memory)
original.close()
for statements in (
        ["UPDATE decisions SET visible_pages=visible_pages+1 WHERE side=1 AND dispatch_id=2"],
        ["UPDATE decisions SET sample_ns=sample_ns-1 WHERE side=1 AND dispatch_id=6"],
        [f"DELETE FROM {table} WHERE id=6" for table in ("impact","requests","decisions")]):
    for statement in statements:
        assert memory.execute(statement).rowcount>0
    try:
        intervention(memory,*meta)
    except ValueError:
        memory.rollback()
    else:
        raise AssertionError(statements)
memory.close()
alt = compare(source/"least", source/"override", out/"changed", ttft_ms="6.5")
assert alt["crossing"] == {"both_met": 3, "new_miss": 4}
assert alt["before"]["p90_ttft_ns"] == 6280464 and alt["after"]["p90_ttft_ns"] == 6920600
assert alt["first_dispatch_change"]["id"] == 2
assert alt["event_comparison"]["before"]["id"] == 2
assert alt["intervention"]["verified"] and alt["intervention"]["later_proposals_changed"] == 1
db = sqlite3.connect(out/"changed/evidence.sqlite")
db.row_factory = sqlite3.Row
detail = request_detail(db, 0)
assert detail["impact"]["delta_e2e_ns"] == 640136
assert len(detail["events"]) == 8 and len(detail["decisions"]) == 2
db.close()
print("native", alt["crossing"], alt["intervention"])

# Synthetic retry fixture. An unrelated earlier completion is deliberately written last.
for label, data in [
        ("left", [(1,1,3,7,8,"complete"), (1,0,0,"","","timeout"), (2,0,1,2,3,"complete")]),
        ("right", [(1,0,0,"","","cancelled"), (0,0,8,9,10,"complete"), (1,1,3,5,10,"complete")])]:
    folder = out / label
    folder.mkdir()
    with (folder/"requests.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(("id", "attempt", "send", "first", "finish", "status"))
        w.writerows(data)
    (folder/"events.csv").write_text(
        "event_id,time_ns,seq,kind,id,attempt\n0,0,0,send,1,0\n1,1,0,wait,1,\n2,3,0,send,1,1\n")
report = compare(out/"left", out/"right", out/"mixed", ttft_ms="0.000002")
assert report["presence"] == {"paired": 1, "added": 1, "missing": 1, "incomplete": 1}
assert report["effect"] == {"mixed": 1} and report["crossing"]["recovered"] == 1
assert report["before_status"]["timeout"] == 1 and report["after_status"]["cancelled"] == 1
db = sqlite3.connect(out/"mixed/evidence.sqlite")
db.row_factory = sqlite3.Row
assert [e["event_id"] for e in request_detail(db, 1, 1)["events"]] == [2,2]
db.close()
print("synthetic", report["crossing"], report["effect"])
