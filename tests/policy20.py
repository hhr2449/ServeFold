"""Focused U06 replay. Usage: python3 tests/policy20.py NEW_OUTPUT_DIRECTORY."""
import csv
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys


root = Path(__file__).resolve().parents[1]
out = Path(sys.argv[1]).resolve()
out.mkdir()
policy = root / "bin/servefold-policy"
reference = root / "bin/servefold-H"
example, probe = out / "example.so", out / "probe.so"
none = ("-", "-", "-")
shared = (1, 1, 3, 40, 16, 20)
pressure = (1, 0, 2, 32, 5, 0)
private = (0, 0, 2, 16, 8, 0)
manifest = []


def run(label, *cmd, fault="", error=""):
    args = list(map(str, cmd))
    p = subprocess.run(args, capture_output=True, text=True,
                       env={**os.environ, "SF20_TEST_FAULT": fault})
    (out / f"{label}.stdout").write_text(p.stdout)
    (out / f"{label}.stderr").write_text(p.stderr)
    manifest.append(dict(case=label, args=args, fault=fault, exit=p.returncode,
                         expected_error=error))
    (out / "runs.json").write_text(json.dumps(manifest, indent=2))
    assert p.returncode == (2 if error else 0), (label, p.returncode, p.stderr)
    if error:
        assert error in p.stderr and not p.stdout, (label, error, p.stderr)
    return p.stdout


def kvt(label, apc, widths, rows):
    path = out / f"{label}.kvt"
    with path.open("xb") as f:
        f.write(struct.pack("<4siii", b"KVT1", apc, sum(widths), len(widths)))
        for w in widths:
            f.write(struct.pack("<i", w))
        f.write(struct.pack("<i", len(rows)))
        for t, p, d, keys in rows:
            f.write(struct.pack("<qiiiii", t, p, d, -1, 0, len(keys)))
            for k in keys:
                f.write(struct.pack("<i", k))
    return path


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def replay(label, trace, config, plugins, *, fault="", error=""):
    requests, events = out / f"{label}.csv", out / f"{label}.events.csv"
    result = run(label, policy, trace, *config, *plugins, requests, events, fault=fault, error=error)
    if error:
        assert not requests.exists()
        return
    summary = json.loads(result)
    ledger = read(events)
    rows = read(requests)
    assert len(ledger) == summary["event_rows"] and len(rows) == summary["requests"]
    prior, seq, free = -1, -1, config[4]
    grants, completions, preemptions = [], [], []
    for i, event in enumerate(ledger):
        t, eid = int(event["time_ns"]), int(event["event_id"])
        seq = seq + 1 if prior == t else 0
        assert prior <= t and eid == i and int(event["seq"]) == seq
        prior = t
        kind, amount = event["kind"], int(event["amount"])
        if kind in ("reserve", "pin"):
            free -= amount
        elif kind == "release":
            free += amount
        elif kind == "grant":
            grants.append((t, int(event["id"]), amount))
        elif kind == "finish":
            completions.append((t, int(event["id"])))
        elif kind == "preempt":
            preemptions.append((t, int(event["id"])))
        assert 0 <= free <= config[4]
    assert free == summary["free_at_drain"] == config[4]
    assert sorted(completions) == sorted((int(r["finish"]), int(r["id"])) for r in rows)
    assert sum(g[2] for g in grants) == summary["computed"]
    assert len(preemptions) == summary["preempt"]
    return summary, rows, grants, preemptions


def compare(label, trace, config, plugins):
    apc, reserve, batch, budget, cap, chunk = config
    prefix = out / ("ref_" + label)
    dump = run("ref_" + label, reference, trace, prefix, cap, 1, 1, batch, budget, apc,
               reserve, 1, *([f"--chunk={chunk}"] if chunk else []))
    expected = read(Path(f"{prefix}.{cap}.1.csv"))
    grants, preemptions = [], []
    for line in dump.splitlines():
        if line.startswith("S "):
            fields = line.split()
            t = int(fields[2])
            for part in fields[4:fields.index("F")]:
                if part.startswith("-"):
                    preemptions.append((t, int(part[1:])))
                else:
                    j, k, _, _ = map(int, part.split(","))
                    grants.append((t, j, k))
    result = replay(label, trace, config, plugins)
    summary, rows, measured, evicted = result
    assert (rows, measured, evicted) == (expected, grants, preemptions), label
    print(label, "reference", len(rows), "requests", len(grants), "ordered grants",
          len(preemptions), "preemptions, all equal")
    return result


run("build_example", "g++", "-std=c++20", "-O2", "-fPIC", "-shared", "-I", root / "src",
    root / "examples/policy20.cpp", "-o", example)
run("build_probe", "cc", "-std=c11", "-O2", "-fPIC", "-shared", "-I", root / "src",
    root / "tests/policy20_probe.c", "-o", probe)
rows = [(0, 40, 4, [0]), (0, 40, 2, [0]), (0, 8, 2, []),
        (12000000, 17, 1, [0]), (99000000, 17, 1, [0])]
a = kvt("shared", 1, [1], rows)
b = kvt("pressure", 1, [], [(0, 50, 2, [])] * 3)
c = kvt("private", 0, [], [(0, 17, 2, []), (50000, 8, 1, [])])
before = compare("identity", a, shared, (probe, probe, probe))
assert before[0]["hit"] > 0 and before[0]["covered_steps"] == before[0]["steps"]
victims = compare("pressure", b, pressure, ("-", probe, probe))
assert victims[0]["preempt"] > 0
compare("private", c, private, none)
sched = replay("schedule", a, shared, (example, "-", "-"))
admit = replay("admission", a, shared, ("-", example, "-"))
cost = replay("cost", a, shared, ("-", "-", example))
joint = replay("all", a, shared, (example, example, example))
assert sched[2][2] != before[2][2] and sched[2][2][1:] == (1, 4)
assert admit[0]["deferred"] > 0 and admit[1][2]["admit"] != before[1][2]["admit"]
assert cost[1][1]["first"] != before[1][1]["first"]
assert 0 < cost[0]["covered_steps"] < cost[0]["steps"]
assert all(joint[0][k] > 0 for k in ("scheduler_calls", "deferred", "model_calls"))
print("first differing grant", before[2][2], "->", sched[2][2])
print("id 2 admission", before[1][2]["admit"], "->", admit[1][2]["admit"])
print("id 1 first token", before[1][1]["first"], "->", cost[1][1]["first"])
print("joint", joint[0])
for fault, text in {
    "unknown": "exactly once", "repeat": "exactly once", "empty": "illegal token",
    "over": "illegal token", "schedule_error": "Scheduler callback failed",
    "reject_all": "idle deferral", "bad_enum": "expected 0 or 1",
    "zero": "positive ns", "bad_coverage": "coverage 0 or 1",
    "overflow": "time outside", "price_error": "PerformanceModel callback failed",
}.items():
    replay("fault_" + fault, a, shared, (probe, probe, probe), fault=fault, error=text)
replay("page_limit", b, pressure, (probe, "-", "-"), error="exceeds available pages")
replay("bad_reserve", a, (1, 2, *shared[2:]), none, error="invalid reserve")
print("13 invalid actions/configurations rejected")
for path in (a, b, c, policy, reference, example, probe):
    print(hashlib.sha256(path.read_bytes()).hexdigest(), path.name)
