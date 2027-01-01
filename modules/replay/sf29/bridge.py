"""Offline projection of a completion DAG between live24 and scripted replay."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

from .api import effective_config, fingerprint
from .fast import _encode, _price

LIVE = "ServeFold.live24/1"
FORMAT = "ServeFold.bridge31/1"


def _read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write(path, obj):
    with path.open("x", encoding="utf-8") as out:
        json.dump(obj, out, ensure_ascii=False, allow_nan=False, indent=2)
        out.write("\n")


def _legacy():
    # Reuse the actual in-tree live24 input compiler, including deployment
    # constraints. It imports its sibling modules by their historical names.
    directory = Path(__file__).resolve().parents[3] / "python"
    if not (directory / "live24.py").is_file():
        raise ImportError("bridge requires the full ServeFold tree with python/live24.py")
    sys.path.insert(0, str(directory))
    try:
        import live24
        import inspect24
        return live24, inspect24
    finally:
        sys.path.pop(0)


def _script_check(case):
    # This is the Fast wire encoder, not a request to start the executable.
    _encode(case, False, "0.31.0")


def _to_live(case, settings):
    _script_check(case)
    rows = case["requests"]
    # Keep string names wherever possible. Never alias 7 and "7".
    names = {r["id"]: r["id"] for r in rows}
    if not all(type(k) is str and k for k in names):
        if "override" in settings:
            raise ValueError("live override requires nonempty string IDs throughout the script")
        names = {key: f"r{i}" for i, key in enumerate(names)}
    if settings.get("key_pages", 1) != 1:
        raise ValueError("script to live24 requires key_pages=1 for exact 16-token prefix groups")
    requests, labels, indices = [], {}, {}
    for i, row in enumerate(rows):
        if row.get("priority", 0):
            raise ValueError(f"requests[{i}].priority: live24 cannot express per-request priorities")
        indices[row["id"]] = i
        prompt = row["prompt_ids"]
        keys = [labels.setdefault(tuple(prompt[j:j+16]), len(labels))
                for j in range(0, len(prompt)-15, 16)]
        requests.append(dict(id=names[row["id"]], p=len(prompt), d=len(row["output_ids"]),
                             floor_ns=row["arrival_ns"], keys=keys))
    for edge in case.get("links", {}).get("edges", []):
        a, b = edge["parent"], edge["child"]
        if indices[a] >= indices[b]:
            raise ValueError(f"edge {a!r} -> {b!r}: live24 requires parent-first input order; "
                             "sorting would change same-time ties")
        requests[indices[b]].setdefault("parents", []).append(dict(id=names[a], lag_ns=edge["lag_ns"]))
    return dict(settings, requests=requests)


def _block(tag, n):
    # Base 8192, with a separate first token for private fragments.
    return [tag, n % 8192, (n >> 13) % 8192, n >> 26] + [0] * 12


def _to_script(live, settings):
    base = _price(settings["clock"])[0]
    width = live.get("key_pages", 1)
    requests, edges, proofs = [], [], []
    earliest_end, labels = {}, {}
    for i, row in enumerate(live["requests"]):
        name, p, d = row["id"], row["p"], row["d"]
        for field in ("tools", "model_timeout_ns", "retries", "retry_ns", "cancel_ns"):
            if field in row:
                raise ValueError(f"requests[{i}].{field}: replay supports completion edges only; "
                                 "run this workflow directly with live24")
        if p + d > 65536:
            raise ValueError(f"requests[{i}]: replay context exceeds 65536 tokens")
        floor = row.get("floor_ns", 0)
        bounds = []
        for parent in row.get("parents", []):
            key, lag = parent["id"], parent.get("lag_ns", 0)
            edges.append(dict(parent=key, child=name, lag_ns=lag))
            bounds.append(earliest_end[key] + lag)
        # Each scripted output requires its own positive-price work step.
        # A child cannot have an absolute floor in replay. Drop it only
        # when the replay clock proves it redundant for every schedule.
        arrival = max(bounds) if bounds else floor
        if bounds and floor:
            if floor > arrival:
                raise ValueError(f"requests[{i}].floor_ns={floor}: parent completion is only "
                                 f"guaranteed to release at or after {arrival} ns; "
                                 "cannot remove a potentially binding floor")
            proofs.append(dict(id=name, floor_ns=floor, replay_lower_bound_ns=arrival))
        earliest_end[name] = arrival + d * base
        # A full page inherits its ancestor path on both sides. Grouped
        # keys must diverge on the first fragment of a different group.
        tokens = []
        for key in row.get("keys", []):
            tokens.extend(_block(0, labels.setdefault(key, len(labels))) * width)
        # Continue the private marker through the output if the last
        # prompt page is partial, so appending tokens cannot invent a hit.
        tokens.extend(_block(1, i) * ((p + d - len(tokens) + 15) // 16))
        requests.append(dict(id=name, arrival_ns=0 if bounds else floor,
                             prompt_ids=tokens[:p], output_ids=tokens[p:p+d]))
    return dict(settings, requests=requests, links=dict(edges=edges)), proofs


def prepare(source, settings, *, synthetic=False):
    """Return both executable inputs and an explicit, typed identity map."""
    if not isinstance(source, dict) or not isinstance(settings, dict):
        raise ValueError("expected a workload object and a settings object")
    if {"requests", "links"} & settings.keys():
        raise ValueError("--settings must contain only the other engine's settings, no requests or links")
    from_live = source.get("schema") == LIVE
    if "schema" in source and not from_live:
        raise ValueError("expected one live24 workflow or one replay script, not a batch")
    if from_live != synthetic:
        raise ValueError("use --synthetic only for a live24 input; live24 has no original token IDs")
    if from_live:
        live = source
        if "compare" in live or "pricing" in live:
            raise ValueError("bridge requires a single resolved live24 input without compare or pricing; "
                             "run multi-arm comparisons and external pricing with live24")
        _legacy()[0].compile_plan(live)
        replay, proofs = _to_script(live, settings)
        _script_check(replay)
    else:
        live, replay, proofs = _to_live(source, settings), source, []
        _legacy()[0].compile_plan(live)
    ids = [dict(row=i, live_id=a["id"], replay_id=b["id"])
           for i, (a, b) in enumerate(zip(live["requests"], replay["requests"], strict=True))]
    manifest = dict(schema=FORMAT, source="live24" if from_live else "replay",
                    live_sha256=fingerprint(live), replay_sha256=fingerprint(replay),
                    synthetic_ids=synthetic, rows=ids, redundant_floors=proofs,
                    live_key_tokens=16 * live.get("key_pages", 1),
                    replay_page_tokens=replay["config"]["page_size"],
                    scope="Order, lengths, roots, completion joins and full prompt prefix groups.",
                    limits="No token recovery from live24. Generated-token sharing, page hits, routing, "
                           "preemption, device pricing and scheduling are engine-specific.")
    return live, replay, manifest


def _observe(label, arrival, first, end, row, finished):
    floor = row.get("floor_ns", 0)
    bounds = {e["id"]: finished[e["id"]] + e.get("lag_ns", 0) for e in row.get("parents", [])}
    ready = max([floor, *bounds.values()])
    if arrival != ready or not arrival < first <= end:
        raise ValueError(f"{label} release or event order disagrees at {row['id']!r}; expected {ready} ns")
    finished[row["id"]] = end
    return dict(arrival_ns=arrival, first_ns=first, finish_ns=end, ttft_ns=first-arrival, e2e_ns=end-arrival,
                binding_parents=[name for name, at in bounds.items() if at == ready],
                floor_binding=floor == ready)


def _check_live(directory, live):
    _, inspect = _legacy()
    receipt, summary = inspect.checked_result(directory)
    n = len(live["requests"])
    if (summary["schema"] != LIVE or summary["status"] != "complete" or
            receipt["version"] != summary["version"] or "logical.csv" not in receipt["files"] or
            fingerprint(_read(directory / "config.json")) != fingerprint(live) or
            summary["completed"] != n or summary["dispatched"] != n):
        raise ValueError("live24 requires a complete single run with the prepared configuration")
    records = inspect.select(directory / "logical.csv", "id", {r["id"] for r in live["requests"]})
    return receipt, summary, records


def _check_replay(result, case):
    if (result["receipt_format"] != "sf29/v2" or result["case_sha256"] != fingerprint(case)
            or result["effective_config"] != effective_config(case["config"])
            or result["clock"] != case["clock"]):
        raise ValueError("expected an audit run receipt for the prepared replay input")
    rows = {r["id"]: r for r in result["rows"]}
    if len(rows) != len(case["requests"]) or len(rows) != len(result["rows"]):
        raise ValueError("missing or duplicate replay rows")
    return rows


def _score(rows, limits, *, retain=False):
    passed = {"live": 0, "replay": 0}
    changed, decisions = [], []
    for row in rows:
        missed = {k: [name for name in limits if row[k][name] > limits[name]] for k in passed}
        for k, issues in missed.items():
            passed[k] += not issues
            if retain:
                row[k].update(missed=issues, passed=not issues)
        if bool(missed["live"]) != bool(missed["replay"]):
            changed.append(row["row"])
        if not retain:
            decisions.append(dict(row=row["row"], missed=missed))
    score = dict(limits=limits, total=len(rows), passed=passed, changed_rows=changed)
    if not retain:
        score["decisions"] = decisions
    return score


def report(directory, live_run, replay_run, *, limits_ns=None):
    """Bind real output files to a prepared pair and compare user-visible clocks."""
    if limits_ns is not None and (len(limits_ns) != 2 or any(type(t) is not int or t < 0 for t in limits_ns)):
        raise ValueError("both latency limits must be nonnegative integer ns")
    manifest = _read(directory / "bridge.json")
    live = _read(directory / "live.json")
    case = _read(directory / "replay.json")
    if (manifest["schema"] != FORMAT or fingerprint(live) != manifest["live_sha256"] or
            fingerprint(case) != manifest["replay_sha256"]):
        raise ValueError("prepared inputs changed; prepare a fresh pair")
    receipt, summary, records = _check_live(live_run, live)
    result = _read(replay_run)
    replay_rows = _check_replay(result, case)
    slo = live.get("slo")
    rows, live_ends, script_ends = [], {}, {}
    times = ("arrival_ns", "first_ns", "finish_ns", "ttft_ns", "e2e_ns")
    pairs = zip(manifest["rows"], live["requests"], case["requests"], records, strict=True)
    for i, (mapping, req, script, x) in enumerate(pairs):
        a, b = req["id"], script["id"]
        if (mapping != dict(row=i, live_id=a, replay_id=b) or x["id"] != a or x["row"] != i
                or x["result"] != "success" or x["attempt"] != 0):
            raise ValueError(f"unexpected identity, attempt or outcome at row {i}")
        y = replay_rows[b]
        if (type(y["id"]) is not type(b) or y["output_ids"] != script["output_ids"] or
                len(y["token_ns"]) != req["d"] or y["token_ns"][0] != y["first_ns"] or
                y["token_ns"][-1] != y["finish_ns"]):
            raise ValueError(f"replay output disagrees at row {i}")
        u = _observe("live24", x["arrival_ns"], x["first_ns"], x["end_ns"], req, live_ends)
        v = _observe("replay", y["arrival_ns"], y["first_ns"], y["finish_ns"], req, script_ends)
        if any(x[k] != u[k] for k in ("ttft_ns", "e2e_ns")):
            raise ValueError(f"live24 duration disagrees at row {i}")
        u.update(dispatch_id=x["dispatch_id"], p=x["p"], d=x["d"])
        v.update(submitted_ns=y["submitted_ns"])
        rows.append(dict(**mapping, live=u, replay=v, replay_minus_live={k: v[k]-u[k] for k in times}))
    if sorted(r["live"]["dispatch_id"] for r in rows) != list(range(len(rows))):
        raise ValueError("incomplete or duplicate live24 dispatch IDs")
    differing = [r["row"] for r in rows if any(r["replay_minus_live"].values())]
    score = None
    if slo:
        score = _score(rows, slo, retain=True)
        if score["passed"]["live"] != summary["passed"] or any(
                r["live"]["passed"] != x["passed"] for r, x in zip(rows, records, strict=True)):
            raise ValueError("live24 SLO disagrees with recorded outcomes")
    recheck = None
    if limits_ns is not None:
        ttft, e2e = limits_ns
        recheck = _score(rows, dict(ttft_ns=ttft, e2e_ns=e2e))
    first = rows[differing[0]] if differing else None
    return dict(schema=FORMAT, observation="same workload, different service models",
                source=manifest["source"], synthetic_ids=manifest["synthetic_ids"],
                limits=manifest["limits"], first_changed=first, changed_rows=differing,
                release_changes=[r["row"] for r in rows if r["replay_minus_live"]["arrival_ns"]],
                live=dict(version=summary["version"], implementation=receipt["implementation"],
                          native_sha256=receipt["native"], route=summary["route"],
                          deployment=summary["deployment"], first_token=summary["first_token"],
                          override_applied=summary["override_applied"], drain_ns=summary["drain_ns"],
                          last_finish_ns=max(live_ends.values()), case_sha256=manifest["live_sha256"],
                          logical_sha256=receipt["files"]["logical.csv"]),
                replay=dict(requested_backend=result["requested_backend"], backend=result["backend"],
                            servefold_version=result["servefold_version"], version=result["version"],
                            fast_target=result.get("fast_runtime", {}).get("target"),
                            fallback=result["fallback"], binary_sha256=result.get("binary_sha256"),
                            effective_config=result["effective_config"],
                            local_prefill_interval=result["local_prefill_interval"], clock=result["clock"],
                            last_finish_ns=max(script_ends.values()), case_sha256=manifest["replay_sha256"],
                            receipt_sha256=sha256(replay_run.read_bytes()).hexdigest()),
                joint_slo=score, recheck=recheck, rows=rows)


def main(argv):
    parser = argparse.ArgumentParser(prog="servefold audit bridge",
                                     description="Prepare one request DAG for two engines or read both runs offline.")
    sub = parser.add_subparsers(dest="action", required=True)
    build = sub.add_parser("prepare", help="write live.json, replay.json and a typed row map to a new folder")
    build.add_argument("input", type=Path, help="a replay case or a single live24 workflow")
    build.add_argument("--settings", required=True, type=Path, help="settings for the other engine, without requests")
    build.add_argument("--synthetic", action="store_true", help="explicitly allow synthetic tokens from live24 keys")
    build.add_argument("--out", required=True, type=Path, help="new directory")
    show = sub.add_parser("report", help="compare two recorded runs in input order; no engine is started")
    show.add_argument("directory", type=Path, help="directory written by prepare")
    show.add_argument("--live", required=True, type=Path, help="live24 output directory")
    show.add_argument("--replay", required=True, type=Path, help="single audit run output JSON")
    show.add_argument("--limits-ns", nargs=2, type=int, metavar=("TTFT", "E2E"),
                      help="also score both runs at two new inclusive latency limits, without simulation")
    show.add_argument("--out", required=True, type=Path, help="new JSON file")
    args = parser.parse_args(argv)
    try:
        if args.action == "prepare":
            a, b, manifest = prepare(_read(args.input), _read(args.settings), synthetic=args.synthetic)
            args.out.mkdir(parents=True)
            for name, obj in (("live", a), ("replay", b), ("bridge", manifest)):
                _write(args.out / (name + ".json"), obj)
            info = dict(requests=len(manifest["rows"]), synthetic_ids=manifest["synthetic_ids"],
                        limits=manifest["limits"])
        else:
            doc = report(args.directory, args.live, args.replay, limits_ns=args.limits_ns)
            args.out.parent.mkdir(parents=True, exist_ok=True)
            _write(args.out, doc)
            info = dict(requests=len(doc["rows"]), first_changed=doc["first_changed"],
                        release_changes=doc["release_changes"], joint_slo=doc["joint_slo"])
            if doc["recheck"]:
                info["recheck"] = {k: v for k, v in doc["recheck"].items() if k != "decisions"}
    except (OSError, KeyError, ValueError, ImportError, NotImplementedError, csv.Error) as exc:
        print(f"bridge: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(dict(out=str(args.out), **info), ensure_ascii=False))
    return 0
