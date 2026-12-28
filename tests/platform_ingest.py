"""Check the bundled CSV and optionally the pinned first 1,000 Qwen B requests."""
import argparse
import csv
import json
from pathlib import Path
import sys
from types import SimpleNamespace

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "python"))
from ingest20 import ingest
from workload import digest

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("out", type=Path, help="new directory")
parser.add_argument("qwen", type=Path, nargs="?", help="complete Qwen B JSONL file")
parser.add_argument("--native", action="store_true", help="also check cluster.prepare in a built tree")
args = parser.parse_args()
args.out.mkdir()
sample = root / "examples/ingest20/shared.csv"


def check(name, source, expected, **kwargs):
    folder = args.out / name
    m = ingest(source, folder, **kwargs)
    assert m == json.loads((folder / "manifest.json").read_text())
    assert m["trace_sha256"] == digest(folder / "trace.csv")
    assert m["ids_sha256"] == digest(folder / "ids.csv")
    for key, value in expected.items():
        assert m[key] == value, (name, key, m[key], value)
    print(name, json.dumps(m, sort_keys=True))
    if args.native:
        import cluster
        _, meta = cluster.prepare(SimpleNamespace(trace=folder / "trace.csv", out=folder, apc="on"))
        for key in ("requests", "prompt_tokens", "output_tokens", "shared_ids", "page_size"):
            assert m[key] == meta[key], (name, key, m[key], meta[key])
        assert meta["first"] == 0 and meta["last"] == m["span_ns"] and meta["skipped"] == 0
        print(name, "cluster.prepare", json.dumps(meta, sort_keys=True))
    return folder


custom = check("custom", sample, dict(requests=4, origin_ns=1700000000000123456, span_ns=51000001,
                                      tied_arrivals=1, prompt_tokens=155, output_tokens=8,
                                      prompt_pages=9, shared_ids=3, shared_page_uses=7))
with (custom / "trace.csv").open() as f:
    assert list(csv.reader(f))[1:] == [
        ["0", "49", "3", "7 8 2"], ["0", "49", "2", "7 9 2"],
        ["50000001", "49", "1", "7 8 2"], ["51000001", "8", "2", ""]]
window = check("window", sample, dict(start=1, stop=3, requests=2, span_ns=50000001,
                                      shared_ids=1, shared_page_uses=2), start=1, limit=2)
with (window / "ids.csv").open() as f:
    assert list(csv.reader(f))[1:] == [
        ["0", "002", "1", "1700000000000123456"], ["1", "003", "2", "1700000000050123457"]]

bad = args.out / "bad.csv"
for case, body, expected in [
        ("duplicates", "a,0,16,1,16,7\na,2,16,1,16,8", "line 3: duplicate id"),
        ("page", "a,0,32,1,32,7", "page_size"),
        ("clock", "a,2,16,1,16,7\nb,1,16,1,16,8", "line 3: arrival_ns"),
        ("missing", "a,0,16,,16,7", "output_length"),
        ("short", "a,0,15,1,16,7", "complete prompt pages"),
        ("overflow", "a,0,16,1,16,4294967296", "uint32"),
        ("empty-id", ",0,16,1,16,7", "line 2: id")]:
    bad.write_text("id,arrival_ns,input_length,output_length,page_size,prefix\n" + body + "\n")
    dest = args.out / case
    try:
        ingest(bad, dest)
    except ValueError as exc:
        assert expected in str(exc) and not dest.exists(), exc
        print(case, str(exc))
    else:
        raise AssertionError(case)

if args.qwen:
    check("qwen", args.qwen, dict(requests=1000, origin_ns=0, span_ns=40161000000, prompt_tokens=832444,
                                   output_tokens=87821, prompt_pages=51540, shared_ids=3059,
                                   shared_page_uses=26980), format="qwen-b", limit=1000)
print("ingest ok")
