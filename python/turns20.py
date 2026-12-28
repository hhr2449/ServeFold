"""Convert known token continuations into a P16 shared trace and release graph."""
import argparse
import csv
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from api18 import load, save
from engine import CORE
from workload import digest

PAGE = 16


def rows(turns, stream, index, prompt_only):
    history = []
    labels = {}
    edges = []
    index.writerow(["id", "parent", "release_ns", "lag_ns", "prompt", "reply",
                    "processed_pages", "labeled_pages"])
    last = 0
    for i, turn in enumerate(turns):
        if not isinstance(turn, dict):
            raise ValueError(f"turn {i} must be an object")
        extra = turn.keys() - {"parent","namespace","release_ns","lag_ns","append","reply"}
        if extra:
            raise ValueError(f"turn {i} unknown fields {sorted(extra)}")
        release = turn.get("release_ns", 0)
        if type(release) is not int or not last <= release < 2**63:
            raise ValueError(f"turn {i} needs nonnegative, sorted int64 release_ns")
        last = release
        lag = turn.get("lag_ns", 0)
        if type(lag) is not int or not 0 <= lag < 2**63:
            raise ValueError(f"turn {i} needs nonnegative int64 lag_ns")
        parent = turn.get("parent")
        if parent is None:
            namespace = turn.get("namespace", 0)
            if type(namespace) is not int or namespace < 0 or "lag_ns" in turn:
                raise ValueError(f"turn {i} root needs a nonnegative namespace and no lag_ns")
            prefix, tail = (), ()
        else:
            if type(parent) is not int or not 0 <= parent < i or "namespace" in turn:
                raise ValueError(f"turn {i} requires an earlier parent and inherits its namespace")
            namespace, prefix, tail = history[parent]
            edges.append([parent, i, lag])
        for key in ("append", "reply"):
            seq = turn.get(key)
            if not isinstance(seq, list) or not seq or any(type(k) is not int or not 0<=k<2**32 for k in seq):
                raise ValueError(f"turn {i} {key} needs a nonempty list of uint32 token IDs")
        p = PAGE*len(prefix) + len(tail) + len(turn["append"])
        d = len(turn["reply"])
        if p+d > 262144:
            raise ValueError(f"turn {i} exceeds 262144 tokens including its history")
        # Children inherit every token, including the parent's last emitted token.
        # The current request only processed positions through p+d-1.
        suffix = tail + tuple(turn["append"]) + tuple(turn["reply"])
        full = len(suffix)//PAGE*PAGE
        new = tuple(labels.setdefault((namespace, suffix[k:k+PAGE]), len(labels))
                    for k in range(0, full, PAGE))
        path = prefix + new
        history.append((namespace, path, suffix[full:]))
        limit = (p if prompt_only else p+d-1)//PAGE
        print(-1, release, p, d, 0, limit, *path[:limit], file=stream)
        index.writerow([i,parent,release,lag,p,d,(p+d-1)//PAGE,limit])
    return edges


def turns(source, out, *, prompt_only=False):
    """Import a local JSON conversation forest. No prompt or response text is generated."""
    source, out = Path(source).resolve(), Path(out).resolve()
    if out.exists():
        raise ValueError(f"destination exists: {out}")
    data = load(source)
    if not isinstance(data,dict) or set(data)!={"pool","turns"} or not isinstance(data["pool"],dict):
        raise ValueError("expected pool object and ordered turns array")
    if not isinstance(data["turns"],list) or not data["turns"]:
        raise ValueError("turns must be a nonempty array")
    out.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as tmp:
        path = Path(tmp)
        draft = path/"pack.txt"
        with draft.open("x") as f,(path/"ids.csv").open("x", newline="") as g:
            edges = rows(data["turns"], f, csv.writer(g), prompt_only)
        trace = path/"trace.kvt"
        run = subprocess.run([CORE,"--pack",draft,trace,"1"],capture_output=True,text=True)
        if run.returncode:
            raise ValueError(run.stderr.strip())
        packed = json.loads(run.stdout)
        if not packed["ids"]:
            raise ValueError("graph replay needs at least one repeated complete page under a common parent")
        draft.unlink()
        graph = path/"interaction.json"
        save(graph, dict(after=edges))
        save(path/"config.json", dict(trace=trace.name, interaction=graph.name, pool=data["pool"],
                                     admission="grant", model="position", apc="on"))
        meta = dict(schema_version="1.0", page_size=PAGE, source_sha256=digest(source),
                    trace_sha256=digest(trace), interaction_sha256=digest(graph), ids_sha256=digest(path/"ids.csv"),
                    rows=packed["rows"], dependencies=len(edges), shared_ids=packed["ids"],
                    prompt_only=prompt_only, source="user-supplied ordered token continuations")
        save(path/"manifest.json",meta)
        path.rename(out)
    return meta


def cli(argv):
    p = argparse.ArgumentParser(prog="servefold turns", description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--prompt-only", action="store_true", help="omit pages completed during generation")
    try:
        print(json.dumps(turns(**vars(p.parse_args(argv)))))
    except (ValueError, OSError) as exc:
        p.error(str(exc))
