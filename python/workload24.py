"""Prepare auditable, closed-loop ServeFold.live24/1 input from local Parquet files."""
import argparse
from collections import Counter
import csv
import hashlib
import heapq
from itertools import islice
import json
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[1]
WEKA = ROOT / "experiments/external/weka.py"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path, obj):
    path.write_text(json.dumps(obj, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf8")


def write_csv(path, columns, rows):
    with path.open("x", newline="", encoding="utf8") as stream:
        w = csv.DictWriter(stream, columns.split())
        w.writeheader()
        w.writerows(rows)


def weka_tree(play, index, graph, args, labels, edges):
    """Resolve dependencies on a parent's release, including its absolute floor."""
    require(play["block_size"] == 64 and play["hash_id_scope"] == "local",
            f"WEKA row {index}: expected session-local 64-token blocks")
    outer = play["requests"] = [json.loads(s) for s in play["requests"]]
    calls = [r for group in outer for r in group.get("requests", [group])]
    require(calls and any("requests" not in r for r in outer) and
            all(r.get("requests", [r]) for r in outer), f"WEKA row {index}: empty scope")
    for n, row in enumerate(calls):
        p, d = row["in"], row["out"]
        require(type(p) == type(d) == int and min(p, d) > 0 and p + d <= 262144
                and p == len(row["hash_ids"]) * 64, f"WEKA row {index} call {n}: invalid blocks or length")
        require(min(row["t"], row["api_time"]) >= 0, f"WEKA row {index} call {n}: negative time")
    try:
        nodes = {r.key: r for chain in graph(play) for r in chain}
    except AssertionError as exc:
        raise ValueError(f"WEKA row {index}: unsupported scope, timing or call") from exc
    require(len(nodes) == len(calls), f"WEKA row {index}: incomplete graph")
    t0 = min(r.t for r in nodes.values())
    ready = []
    for r in nodes.values():
        i, j = r.key
        r.uid = f"w{index}.{i}" + (f".{j}" if j >= 0 else "")
        r.next_rows = []
        r.pending = len(r.edges)
        if not r.pending:
            heapq.heappush(ready, r.key)
    for r in nodes.values():
        for q, _, _ in r.edges:
            q.next_rows.append(r)
    def ns(ms):
        return ms * 1000000 // args.speed

    emitted = 0
    while ready:
        r = nodes[heapq.heappop(ready)]
        r.floor = 0 if r.edges else r.t - t0
        r.gaps = {}
        for q, kind, gap in r.edges:
            anchor = "finish"
            if kind == "dispatch" or (q.end > r.t and args.clock != "agentx"):
                anchor, gap = "release", r.t - q.t
            elif args.clock == "recorded":
                gap = r.t - q.end
            require(gap >= 0, f"{q.uid} -> {r.uid}: negative {anchor} lag")
            edges.append(dict(parent=q.uid, child=r.uid, kind=kind, anchor=anchor,
                              lag_ns=ns(gap), recorded_gap_ms=r.t-q.end))
            if anchor == "release":
                r.floor = max(r.floor, q.floor + gap)
                for parent, lag in q.gaps.items():
                    r.gaps[parent] = max(r.gaps.get(parent, 0), lag + gap)
            else:
                r.gaps[q.uid] = max(r.gaps.get(q.uid, 0), gap)

        request = dict(id=r.uid, p=r.p, d=r.d, floor_ns=ns(r.floor),
                       parents=[dict(id=k, lag_ns=ns(v)) for k, v in sorted(r.gaps.items())])
        if not args.private:
            keys = []
            parent = -1
            for pos, h in enumerate(r.hashes):
                scope = None if pos < r.shared else r.stream
                key = (parent, index, r.model, scope, h)
                parent = labels.setdefault(key, len(labels))
                if args.key_pages == 4:
                    keys.append(4 * parent)
                else:
                    keys.extend(range(4 * parent, 4 * parent + 4))
            request["keys"] = keys
        i, j = r.key
        yield request, dict(id=r.uid, source_row=index, group=play["id"], outer=i, inner=j,
                            agent=outer[i]["agent_id"] if j >= 0 else "", model=r.model,
                            recorded_ms=r.t, api_ms=r.end-r.t, p=r.p, d=r.d)
        emitted += 1
        for child in r.next_rows:
            child.pending -= 1
            if not child.pending:
                heapq.heappush(ready, child.key)
    require(emitted == len(nodes), f"WEKA row {index}: cycle")


def weka_records(file, rows):
    """Decode only row groups containing a requested physical row."""
    rows = iter(rows)
    target = next(rows)
    end = 0
    for group in range(file.num_row_groups):
        start = end
        end += file.metadata.row_group(group).num_rows
        if target >= end:
            continue
        batches = file.iter_batches(batch_size=1, row_groups=[group], use_threads=False)
        for i, batch in enumerate(batches, start):
            if i != target:
                continue
            yield i, batch
            target = next(rows, None)
            if target is None:
                return
            if target >= end:
                break


def weka(file, args, labels, edges):
    require(__debug__, "WEKA graph requires Python without -O")
    require(args.speed > 0, "--speed must be positive")
    graph = runpy.run_path(str(WEKA))["graph"]
    seen = set()
    rows = args.rows or range(args.start, args.start+args.count)
    for i, batch in weka_records(file, rows):
        play, = batch.to_pylist()
        require(play["id"] and play["id"] not in seen, f"WEKA row {i}: missing or duplicate play")
        seen.add(play["id"])
        yield from weka_tree(play, i, graph, args, labels, edges)
    require(len(seen) == args.count, "incomplete WEKA window")


def polaris(file, args, labels, edges):
    import pyarrow.compute as pc

    require(args.lanes > 0, "--lanes must be positive")
    # A uid split by the window boundary can still look like a valid 16-row batch.
    uid_counts = Counter(file.read(columns=["uid"], use_threads=False).column("uid").to_pylist())
    columns = ["step", "uid", "prompt_token_ids", "response_token_ids"]
    batches = file.iter_batches(batch_size=16, columns=columns, use_threads=False)
    seen = set()
    step_id = None
    previous = {}
    for i, batch in enumerate(islice(batches, args.start, args.start+args.count), args.start):
        steps, uids, prompts, outputs = batch.columns
        step, uid = steps[0].as_py(), uids[0].as_py()
        if step_id is None:
            step_id = step
        require(len(batch) == 16 and type(step) == int and step > 0 and
                steps.to_pylist() == [step_id] * 16 and uid and uid_counts[uid] == 16 and uid not in seen and
                uids.to_pylist() == [uid] * 16, f"POLARIS group {i}: invalid step or uid")
        seen.add(uid)
        tokens = prompts[0].as_py()
        require(tokens and len(tokens) <= 1024 and prompts.to_pylist() == [tokens] * 16 and
                all(type(t) == int and 0 <= t < 151936 for t in tokens), f"POLARIS group {i}: invalid prompt")
        keys = []
        if not args.private:
            parent = -1
            for offset in range(0, len(tokens)-15, 16):
                key = (parent, tuple(tokens[offset:offset+16]))
                parent = labels.setdefault(key, len(labels))
                keys.append(parent)
        lane = (i - args.start) % args.lanes
        parents = [dict(id=name, lag_ns=0) for name in previous.get(lane, ())]
        current = []
        for j, response in enumerate(outputs):
            name = f"s{step}.{i}.{j}"
            require(response.is_valid and 0 < len(response.values) <= 4096 and
                    not response.values.null_count, f"{name}: invalid output")
            limits = pc.min_max(response.values).as_py()
            require(type(limits["min"]) == int and 0 <= limits["min"] <= limits["max"] < 151936,
                    f"{name}: invalid Qwen3 response token id")
            current.append(name)
            for q in parents:
                edges.append(dict(parent=q["id"], child=name, kind="lane", anchor="finish", lag_ns=0))
            request = dict(id=name, p=len(tokens), d=len(response.values), parents=parents, floor_ns=0)
            if keys:
                request["keys"] = keys
            yield request, dict(id=name, source_row=i*16+j, group=uid, step=step,
                                lane=lane, sample=j, p=request["p"], d=request["d"])
        previous[lane] = current
    require(len(seen) == args.count, "incomplete POLARIS window")


def convert(args):
    import pyarrow
    import pyarrow.parquet as pq

    require(not args.out.exists(), f"output already exists: {args.out}")
    if args.kind=="weka" and args.rows:
        require(args.start==0 and sorted(set(args.rows))==args.rows,
                "--rows requires distinct increasing indices without --start")
        args.start,args.count=args.rows[0],len(args.rows)
    require(args.start >= 0 and args.count > 0, "expected --start >= 0 and --count > 0")
    source_sha = sha(args.source)
    if args.expected is not None:
        require(source_sha == args.expected.lower(), "source SHA256 mismatch")
    config = json.loads(args.base.read_text(encoding="utf8"))
    require(config["schema"] == "ServeFold.live24/1", "expected ServeFold.live24/1 base")
    require("override" not in config and not config.get("compare"),
            "remove base override and compare before changing the workload")
    file = pq.ParquetFile(args.source)
    tree = args.kind == "weka"
    args.key_pages = config.get("key_pages", 1)
    require(args.key_pages == 1 or (tree and args.key_pages == 4),
            "POLARIS uses individual pages, WEKA supports key_pages=1 or 4")
    rows = file.metadata.num_rows
    if tree and args.rows:
        require(args.rows[-1]<rows, "WEKA row out of range")
    require(rows % (1 if tree else 16) == 0 and
            (args.start+args.count)*(1 if tree else 16) <= rows, "window exceeds source or partial group")
    labels, edges = {}, []
    reader = weka if tree else polaris
    requests, ids = zip(*reader(file, args, labels, edges))
    config["requests"] = requests
    config["source"] = f"{args.kind} sha256={source_sha} start={args.start} count={args.count}"
    manifest = dict(schema="ServeFold.workload24/1", kind=args.kind, start=args.start,
                    count=args.count, source_sha256=source_sha, source_rows=rows,
                    base_sha256=sha(args.base), converter_sha256=sha(Path(__file__)),
                    pyarrow=pyarrow.__version__, private=args.private,
                    logical=len(ids), prefix_pages=len(labels)*(4 if tree else 1),
                    lengths="64-token block proxy and logged output" if tree else "token id counts",
                    direct_edges=len(edges), compiled_edges=sum(len(x["parents"]) for x in requests),
                    model="assumed live24 deployment, no observed tool or device prices")
    if tree:
        manifest.update(speed=args.speed, clock=args.clock, graph_sha256=sha(WEKA),
                        dependence="observed nesting, offline inferred edges")
        if args.rows:
            manifest.update(rows=args.rows)
            config["source"] = f"weka sha256={source_sha} rows={','.join(map(str,args.rows))}"
    else:
        manifest.update(lanes=args.lanes, step=ids[0]["step"],
                        dependence="observed groups, simulated lane barriers")
    args.out.mkdir(parents=True)
    write_json(args.out / "config.json", config)
    write_csv(args.out / "ids.csv",
              "id source_row group outer inner agent model recorded_ms api_ms step lane sample p d", ids)
    write_csv(args.out / "edges.csv", "parent child kind anchor lag_ns recorded_gap_ms", edges)
    manifest["files"] = {k: sha(args.out / k) for k in ("config.json", "ids.csv", "edges.csv")}
    write_json(args.out / "manifest.json", manifest)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="kind")
    for kind in ("weka", "polaris"):
        cmd = commands.add_parser(kind)
        cmd.add_argument("source", type=Path)
        cmd.add_argument("out", type=Path)
        cmd.add_argument("--base", required=True, type=Path)
        cmd.add_argument("--start", type=int, default=0)
        cmd.add_argument("--expected")
        cmd.add_argument("--private", action="store_true")
        if kind == "weka":
            window = cmd.add_mutually_exclusive_group(required=True)
            window.add_argument("--count",type=int)
            window.add_argument("--rows",type=int,nargs="+",help="increasing physical rows, align first arrivals")
            cmd.add_argument("--speed", type=int, default=1)
            cmd.add_argument("--clock", choices=("inferred", "recorded", "agentx"), default="inferred")
        else:
            cmd.add_argument("--count", type=int, required=True)
            cmd.add_argument("--lanes", type=int, default=2)
    args = parser.parse_args()
    try:
        print(json.dumps(convert(args)))
    except (OSError, ValueError, KeyError, ImportError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
