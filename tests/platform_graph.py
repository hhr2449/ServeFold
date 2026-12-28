"""Join graph and engine streams while preserving dispatch and copy identities."""
from pathlib import Path
import json
import sqlite3
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "python"))
import servefold
from compare20 import request_detail

out = Path(sys.argv[1]).resolve()
out.mkdir()
config = root/"examples/online20/graph.json"
for name, forced in [("base", None), ("changed", {"id":2, "instance":0})]:
    result = servefold.online(config, out=out/name, events=True, override=forced)["metrics"]
    print(name, result["inference_finish_ns"], result["flow_end_ns"], result["tool_timeouts"])
    assert result["flow_end_ns"] > result["inference_finish_ns"]
    assert result["tool_timeouts"] == result["copy_refused"] == 1
diff = servefold.compare(out/"base", out/"changed", out/"diff", ttft_ms=10)
assert diff["intervention"]["verified"] and diff["intervention"]["send_changes"] == 3
db = sqlite3.connect(out/"diff/evidence.sqlite")
db.row_factory = sqlite3.Row
ordered = [r[0] for r in db.execute("SELECT id FROM decisions WHERE side=0 ORDER BY dispatch_id")]
assert ordered == [0,1,2,4,3,5]
kinds = [r[0] for r in db.execute("SELECT kind FROM events WHERE side=0 AND time_ns=16000000 "
                                  "ORDER BY phase,seq,event_id")]
assert kinds[0] == "register" and kinds.index("register") < kinds.index("dispatch")
assert not db.execute("SELECT count(*) FROM events WHERE kind='register' AND id IS NOT NULL").fetchone()[0]
retry = [json.loads(r["state"])["tool_attempt"] for r in request_detail(db, 2)["events"] if r["kind"]=="retry"]
assert retry == ["1", "1"]
db.close()
print(ordered,kinds,retry,diff["intervention"])
