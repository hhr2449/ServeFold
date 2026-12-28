"""Checkpoint compatibility, controlled replays and fail-closed resumption."""
import json
from pathlib import Path
import shutil
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root/"python"))
import servefold

out = Path(sys.argv[1]).resolve()
out.mkdir()
folder = out/"source"
shutil.copytree(root/"examples/online20", folder)
path = folder/"study.json"
work = out/"trial"
first = servefold.study(path, work, max_new=1)
assert first["status"] == "partial" and first["selected"] is None and first["evaluated"] == 1
print("stopped",first["status"], first["evaluated"])
cfg = json.loads(path.read_text())


def mismatch(key):
    try:
        servefold.study(path, work, resume=True)
    except ValueError as exc:
        assert key in str(exc), exc
        print(str(exc))
    else:
        raise AssertionError(key)


for field in ("model", "period_ns"):
    changed = cfg | {"common":cfg["common"] | {field: "stages" if field == "model" else 1}}
    path.write_text(json.dumps(changed))
    mismatch("config")
path.write_text(json.dumps(cfg))
for file, key in (("small.csv","trace_sha256"), ("capped.py","policy_sha256")):
    src = folder/file
    old = src.read_bytes()
    src.write_bytes(old + b"\n")
    mismatch(key)
    src.write_bytes(old)
final = servefold.study(path, work, resume=True)
print(json.dumps(final))
assert final["new_cells"] == 3 and final["reused"] == 1 and len(final["ties"]) >= 2
assert final["intervention"]["alternate"]["crossing"]["new_miss"] == 4
assert final["intervention"]["same"]["effect"] == {"unchanged":7}
manifest = work/"manifest.json"
old = manifest.read_bytes()
manifest.write_text(json.dumps(json.loads(old) | {"software": {}}))
mismatch("software")
manifest.write_bytes(old)
table = work/"cells/round-robin/requests.csv"
old = table.read_bytes()
table.write_bytes(old + b"\n")
mismatch("checkpoint file changed")
table.write_bytes(old)
