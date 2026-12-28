"""Cross-check a zero-ready interval and cache expiry on a reused slot."""
import csv
import json
from pathlib import Path
import sqlite3
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root/"python"))
import servefold
from compare20 import request_detail

out = Path(sys.argv[1]).resolve()
config = root/"examples/online20/scale-study.json"
r = servefold.study(config, out)
assert r["intervention"]["alternate"]["intervention"]["verified"]
base = out/"cells/affinity"
metrics = json.loads((base/"metrics.json").read_text())
with (base/"requests.csv").open() as stream:
    by_id = {int(x["id"]):x for x in csv.DictReader(stream)}
with sqlite3.connect(out/"control/alternate-diff/evidence.sqlite") as db:
    db.row_factory = sqlite3.Row
    p = request_detail(db,4)
    assert p["requests"][0]["send_ns"] == 33000000
    assert p["decisions"][0]["send_ns"] == 40000000
    assert [int(by_id[i]["instance"]) for i in range(6)] == [0,0,1,1,2,2]
    assert [int(by_id[i]["hit"]) for i in (1,3,4,5)] == [16,0,0,16]
    life = db.execute("SELECT time_ns,kind FROM events WHERE source='lifecycle' AND side=0 ORDER BY time_ns,seq")
    assert [tuple(x) for x in life if x["kind"]=="drained"] == [(31000000,"drained"),(41000000,"drained")]
    assert metrics["gpu_ns"] == 31000000 + 31000000 + metrics["scale_end_ns"] - 35000000
    print(json.dumps({"metrics":metrics, "decision_id4":p["decisions"], "effect":r["intervention"]}))
