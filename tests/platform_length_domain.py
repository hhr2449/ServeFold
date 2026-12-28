"""Check the bundled clock's length boundary, including truncation and indexed lookup."""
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
out.mkdir()
trace = out/"boundary.csv"
source = [(2047,1,None), (2047,2,None), (2047,4,1), (2048,1,None), (17,2,None),
          (17,3,None), (18,2,None), (4095,2,None), (32,1,None), (8192,2,None)]
with trace.open("x", newline="") as f:
    w = csv.writer(f)
    w.writerow(["arrival_ns","input_length","output_length","stop_after","prefix"])
    for i, (p,d,cap) in enumerate(source):
        w.writerow([i*100000000,p,d,cap,"7"])
expected = [int(p+min(d,cap or d)>2048) for p,d,cap in source]
config = dict(kind="cluster", pool=dict(instances=2,pages=1024,batch=4,budget=256),
              model="rtx4090",route="least",admission="known")
a = servefold.simulate(config, trace, out/"shared", summary_only=True)
b = servefold.online(config | {"apc":"off"}, trace, out/"private")
c = servefold.online(config, trace, out/"online")
domains=[]
for folder in (out/"shared/000000",out/"private",out/"online"):
    domain = json.loads((folder/"analysis.json").read_bytes())["length_domain"]
    data = (folder/"outside2048.bits").read_bytes()
    assert domain["outside"] == sum(expected) and domain["rows"] == len(expected)
    assert domain["first_id"] == expected.index(1) and domain["longest"] == 8194
    assert [int.from_bytes(data,"little") >> i & 1 for i in range(len(expected))] == expected
    domains.append(domain)
assert domains[0]==domains[1]==domains[2]
assert not (out/"shared/000000/requests.csv").exists()
servefold.compare(out/"online",out/"online",out/"index",ttft_ms=250)
db=sqlite3.connect(out/"index/evidence.sqlite")
db.row_factory=sqlite3.Row
for i,flag in enumerate(expected):
    assert [r["outside_length"] for r in request_detail(db,i)["requests"]]==[flag,flag]
db.close()
print(json.dumps(dict(expected=expected, domain=domains[0], matching_views=3, checked_ids=len(expected))))
