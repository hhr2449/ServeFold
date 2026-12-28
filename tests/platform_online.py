"""Small end-to-end SDK checks using actual native decisions, not a simulated callback."""
import csv
import json
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "python"))
import servefold

out = Path(sys.argv[1]).resolve()
out.mkdir()
example = root / "examples/online20"
cfg = json.loads((example / "pool.json").read_text())
cfg["trace"] = str(example / "small.csv")
observed = []


def cold(view):
    assert not any(hasattr(view, x) for x in ("output_length", "end", "future", "requests"))
    observed.append([(w.unfinished, w.visible_prefix_pages) for w in view.workers])
    return min(view.workers, key=lambda w: (w.visible_prefix_pages, w.unfinished, w.instance)).instance


def rows(path):
    with path.open() as f:
        raw = list(csv.DictReader(f))
    keyed = {int(row["id"]): row for row in raw}
    assert len(keyed) == len(raw) == 7
    return keyed


def run(name, case=cfg, **options):
    folder = out / name
    result = servefold.online(case, out=folder, events=True, **options)
    decisions = rows(folder / "decisions.csv")
    reqs = rows(folder / "requests.csv")
    for i, d in decisions.items():
        assert d["actual_instance"] == reqs[i]["instance"]
        assert d["send_ns"] == reqs[i]["send"] and int(d["sample_ns"]) <= int(d["send_ns"])
        assert int(d["attempt"]) == 0
    print(name, result["callbacks"], [int(decisions[i]["actual_instance"]) for i in sorted(decisions)])
    return decisions, reqs


base, completions = run("least")
offset = 4_000_000
shifted, later = run("offset", cfg | {"first_send_ns": offset})
for i in base:
    assert shifted[i]["actual_instance"] == base[i]["actual_instance"]
    assert all(int(later[i][k])-int(completions[i][k]) == offset for k in ("send","first","finish"))
same, unchanged = run("same", override={"id": 2, "instance": 0})
alt, _ = run("override", override={"id": 2, "instance": 1})
assert completions == unchanged and same[2]["action"] == "override"
assert all(alt[i] == base[i] for i in (0, 1))
assert alt[2]["proposed_instance"] == base[2]["actual_instance"] != alt[2]["actual_instance"]
assert alt[3]["proposed_instance"] != base[3]["proposed_instance"]
picked, _ = run("cold", policy=cold)
assert observed[4] == [(0, 1), (0, 0)] and picked[4]["actual_instance"] == "1"
delayed, hits = run("delayed", cfg | {"route": "kv", "delay_ns": 100000000})
assert delayed[4]["visible_prefix_pages"] == "0" and hits[4]["hit"] == "16"
run("file", example / "pool.json", policy=example / "capped.py")
for name, bad, expected in [
        ("bad-worker", {"policy": lambda v: 2}, "expected worker"),
        ("bool", {"policy": lambda v: True}, "expected worker"),
        ("two", {"override": [{"id": 2, "instance": i} for i in range(2)]}, "single"),
        ("bad-dst", {"override": {"id": 2, "instance": 2}}, "instance must be"),
        ("absent", {"override": {"id": 7, "instance": 0}}, "not present")]:
    try:
        servefold.online(cfg, out=out / name, **bad)
    except ValueError as exc:
        assert expected in str(exc), exc
        print(name, str(exc))
    else:
        raise AssertionError(name)
print("online SDK ok")
