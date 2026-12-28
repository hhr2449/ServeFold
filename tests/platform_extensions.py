"""Compile independent native policies and check their effects through the SDK."""
import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "python"))
import servefold

out = Path(sys.argv[1]).resolve()
out.mkdir()
files = out / "configs"
shutil.copytree(root / "examples/extensions20", files)


def compile_plugin(src, name):
    dst = files / (name + ".so")
    compiler = ["g++", "-std=c++20"] if src.suffix == ".cpp" else ["cc"]
    subprocess.run([*compiler, "-shared", "-fPIC", "-I", root/"src", src, "-o", dst], check=True)
    return dst


def call(label, cfg):
    return servefold.extend(cfg, out=out/label, events=True)


def changed_grant(label):
    with (out/label/"events.csv").open() as f:
        return [(r["time_ns"], r["id"], r["amount"]) for r in csv.DictReader(f) if r["kind"] == "grant"]


compile_plugin(files/"rotate.c", "rotate")
a = call("standard", files/"queue.json")
b = call("rotate", files/"rotate.json")
assert a["scheduler_calls"] == 0 and b["scheduler_calls"] > 0
first = next((x,y) for x,y in zip(changed_grant("standard"), changed_grant("rotate")) if x != y)
print("first grant change", first)
plugin = str(compile_plugin(root/"examples/policy20.cpp", "example"))
cfg = json.loads((files/"queue.json").read_text())
cfg.update(trace=str(files/cfg["trace"]), extensions={k:plugin for k in ("scheduler","admission","model")})
joint = call("joint", cfg)
assert all(joint[k] > 0 for k in ("scheduler_calls", "admission_calls", "deferred", "model_calls"))
assert 0 < joint["covered_steps"] < joint["model_calls"]
print("joint", joint)
host = json.loads((files/"host.json").read_text())
host.update(trace=str(files/host["trace"]))
shared = call("shared", host)
split = call("separate", host | {"link":"separate"})
for data, waits in ((shared, [0,64,130]), (split, [0,0,0])):
    h = data["host"]
    assert h["locked_pages"] == 0 and h["restored_pages"] > 0
    assert [h[k]["wait_ns"] for k in ("pd","write","read")] == waits
    print(h["mode"], waits, h["last_inference_ns"], h["drained_at_ns"])
newest = compile_plugin(root/"examples/host20/newest.c", "newest")
variant = call("newest", host | {"extensions":{"eviction":str(newest)}})
assert variant["host"]["plugin_calls"] == 1 and variant["last_finish_ns"] == 1895
print("eviction", shared["last_finish_ns"], variant["last_finish_ns"])
