"""Check the single-workflow measurement sidecars and their use in request comparisons."""
import json
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
driver = [sys.executable,"-B",str(root/"servefold")]
out = Path(sys.argv[1]).resolve()
out.mkdir()
for label,rule in (("least",[]),("forced",["--override",'{"id":2,"instance":1}'])):
    subprocess.run([*driver,"measure","online","--config",root/"examples/online20/pool.json",
                    "--events","--out",out/label,*rule],check=True,stdout=subprocess.DEVNULL)
d = subprocess.check_output([*driver,"compare",out/"least",out/"forced",
                             "--ttft-ms","6.5","--out",out/"diff"])
summary = json.loads(d)
for path,r in zip(("least","forced"),summary["runs"],strict=True):
    m = json.loads((out/path/"execution.json").read_text())
    assert m["peak_bytes"]==r["peak_bytes"]>0 and r["wall_s"]>r["native_s"] and r["cpu_s"]>0
    print(path,m["sample_count"],m["peak_processes"],m["peak_bytes"],m["wall_s"])
assert summary["intervention"]["verified"] and summary["intervention"]["later_proposals_changed"]>0
