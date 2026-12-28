"""Run a resumable online comparison with optional controlled rerouting."""
import argparse
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import re
import time
from uuid import uuid4

from api18 import load, load_config, save
from compare20 import compare
from engine import CORE
from online20 import BINARY, clock_path, online
from workload import digest


def signature(obj):
    return sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def software():
    root = CORE.parents[1]
    files = [CORE, BINARY, root/"servefold", *sorted((root/"python").glob("*.py"))]
    return {"python": platform.python_version(),
            "files": {str(f.relative_to(root)): digest(f) for f in files}}


def prepare(config, trace):
    base = Path.cwd()
    if isinstance(config, (str, Path)):
        path = Path(config).resolve()
        base, config = path.parent, load_config(path)
    if not isinstance(config, dict):
        raise ValueError("study expects a JSON object")
    unknown = config.keys() - {"trace", "common", "cases", "intervention", "events", "seed", "window"}
    if unknown:
        raise ValueError(f"unknown study fields {sorted(unknown)}")
    common, cases = config["common"], config["cases"]
    if not isinstance(common, dict) or not isinstance(cases, list) or not cases:
        raise ValueError("expected common settings and a nonempty cases list")
    if {"policy", "route", "parameters", "trace", "out", "seed"} & common.keys():
        raise ValueError("set the trace and seed at study level and routes in cases")
    if not isinstance(common.get("pool"), dict):
        raise ValueError("supply an inline common.pool object")
    if type(config.get("events", False)) is not bool or type(config.get("seed", 0)) is not int:
        raise ValueError("events must be boolean and seed an integer")
    trace = Path(trace).resolve() if trace else (base/config["trace"]).resolve()
    rows, policies, external = {}, {}, {}
    config_base = dict(common)
    if "lifecycle" in common:
        life = (base / common["lifecycle"]).resolve()
        config_base["lifecycle"] = str(life)
        external["lifecycle_sha256"] = digest(life)
    if "interaction" in common:
        graph = (base / common["interaction"]).resolve()
        config_base["interaction"] = str(graph)
        external["interaction_sha256"] = digest(graph)
    clock = clock_path(common.get("model", "position"), base)
    if isinstance(clock, Path):
        external["profile_sha256"] = digest(clock)
        if isinstance(common["model"], dict):
            config_base["model"] = {"profile": str(clock)}
    for item in cases:
        if not isinstance(item, dict) or item.keys() - {"name", "route", "policy", "parameters"}:
            raise ValueError("each case requires name, route or policy, and optional parameters")
        name = item["name"]
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}", name) or name in rows:
            raise ValueError(f"invalid or duplicate candidate name {name!r}")
        if ("route" in item) == ("policy" in item):
            raise ValueError(f"{name}: specify one of route or policy")
        row = dict(config_base, seed=config.get("seed", 0))
        if "policy" in item:
            file = (base/item["policy"]).resolve()
            policies[name] = digest(file)
            row.update(policy=str(file), parameters=item.get("parameters", {}))
        else:
            if "parameters" in item:
                raise ValueError(f"{name}: parameters require a Python policy")
            row["route"] = item["route"]
        rows[name] = row
    rule = config.get("intervention")
    if rule is not None:
        if (not isinstance(rule, dict) or rule.get("case") not in rows or
                set(rule) not in ({"case","id","instance"}, {"case","first_visible"})):
            raise ValueError("intervention needs case plus id/instance or first_visible=true")
        if "first_visible" in rule:
            if "lifecycle" in common:
                raise ValueError("lifecycle intervention requires an explicit id and a ready instance")
            if rule["first_visible"] is not True:
                raise ValueError("first_visible must be true")
        elif any(type(rule[k]) is not int or rule[k] < 0 for k in ("id","instance")):
            raise ValueError("intervention requires nonnegative integer id and instance")
        if not {"ttft_ms", "e2e_ms"} & common.get("slo", {}).keys():
            raise ValueError("intervention requires a per-request ttft_ms or e2e_ms for comparison")
    frozen = dict(schema_version="1.0", trace_sha256=digest(trace), config=config,
                  policy_sha256=policies, external=external, software=software(), visibility="online",
                  tie_order="graph priority and id" if "interaction" in common else "source order",
                  page_size=16, clock=common.get("model", "position"),
                  measurement=config.get("window", "entire input, cold start"),
                  diagnostics="events" if config.get("events", False) else "decisions")
    return frozen, trace, rows


def atomic_json(path, value):
    tmp = path.with_suffix(".tmp")
    save(tmp, value)
    os.replace(tmp, path)


def checked(path, fingerprint):
    checkpoint = path/"complete.json"
    if not checkpoint.exists():
        return False
    record = load(checkpoint)
    if record["fingerprint"] != fingerprint:
        raise ValueError(f"{path.name}: checkpoint belongs to a different study")
    for name, checksum in record["sha256"].items():
        if digest(path/name) != checksum:
            raise ValueError(f"{path.name}: checkpoint file changed: {name}")
    return True


def execute_cell(parent, name, frozen, trace, row, override=None, policy_name=None):
    fingerprint = signature([frozen, name, override])
    final = parent/name
    if final.exists():
        if not checked(final, fingerprint):
            raise ValueError(f"{final}: missing completion marker")
        return load(final/"summary.json"), True
    # A stopped process leaves a diagnostic attempt directory, never a reusable cell.
    attempt = parent/("." + name + "-" + uuid4().hex)
    run = online(row, trace, attempt, override=override, events=frozen["config"].get("events", False))
    info = load(attempt/"run.json")
    if info["trace_sha256"] != frozen["trace_sha256"]:
        raise ValueError("trace changed while study was running")
    for label, expected in frozen["external"].items():
        if info.get(label) != expected:
            raise ValueError(f"{label} changed while study was running")
    if "policy" in row and info["router"]["sha256"] != frozen["policy_sha256"][policy_name or name]:
        raise ValueError("policy changed while study was running")
    if info["engine_sha256"] != frozen["software"]["files"]["bin/servefold-cluster"]:
        raise ValueError("native executable changed while study was running")
    checksums = {p.name: digest(p) for p in sorted(attempt.iterdir()) if p.is_file()}
    save(attempt/"complete.json", dict(fingerprint=fingerprint, sha256=checksums))
    attempt.rename(final)
    return run, False


def target(source, rule, workers):
    with (source/"decisions.csv").open(newline="") as stream:
        for row in csv.DictReader(stream):
            original = int(row["actual_instance"])
            if "first_visible" in rule:
                if int(row["visible_prefix_pages"]) < 1 or workers < 2:
                    continue
                other = int(original == 0)
            else:
                if int(row["id"]) != rule["id"]:
                    continue
                other = rule["instance"]
                if other == original or other >= workers:
                    raise ValueError(f"choose a valid alternate instance other than {original}")
            return int(row["id"]), original, other
    if "first_visible" not in rule:
        raise ValueError("requested intervention did not trigger")
    return None

def controlled(out, frozen, trace, rows):
    config = frozen["config"]
    rule = config["intervention"]
    name = rule["case"]
    source = out/"cells"/name
    selected = target(source, rule, load(source/"metrics.json")["workers"])
    if selected is None:
        return {"status":"not_triggered", "reason":"no selected worker with a visible complete page and an alternative"}
    i, actual, other = selected
    bounds = {k:v for k,v in config["common"]["slo"].items() if k in ("ttft_ms","e2e_ms")}
    control = out/"control"
    control.mkdir(exist_ok=True)
    result = {"id":i, "case":name, "status":"complete"}
    for label, worker in (("same",actual), ("alternate",other)):
        forced = dict(id=i, instance=worker)
        execute_cell(control, label, frozen, trace, rows[name], forced, name)
        dest = control/(label+"-diff")
        tag = signature([frozen, name, label, forced])
        if dest.exists():
            if not checked(dest, tag):
                raise ValueError(f"partial impact output {dest}")
            report = load(dest/"comparison.json")
        else:
            temp = control/("."+label+"-diff-"+uuid4().hex)
            report = compare(source, control/label, temp, **bounds)
            checksums = {p.name: digest(p) for p in temp.iterdir() if p.is_file()}
            save(temp/"complete.json", dict(fingerprint=tag, sha256=checksums))
            temp.rename(dest)
        result[label] = {k:report[k] for k in ("intervention","first_dispatch_change","crossing","effect")}
        if not report["intervention"]["verified"]:
            raise ValueError(f"unverified {label} control: {report['intervention']}")
    if digest(source/"requests.csv") != digest(control/"same/requests.csv"):
        raise ValueError("forcing the original choice changed completion records")
    return result


def study(config, out, *, trace=None, resume=False, max_new=None):
    """Execute a frozen candidate list. Resume revalidates all prior result files."""
    start = time.perf_counter()
    frozen, trace, rows = prepare(config, trace)
    if max_new is not None and (type(max_new) is not int or max_new < 1):
        raise ValueError("max_new must be a positive integer")
    out = Path(out).resolve()
    if resume:
        old = load(out/"manifest.json")
        if frozen != old:
            changes = [k for k in frozen if frozen[k] != old.get(k)]
            raise ValueError(f"resume mismatch in {changes}; start a new study directory")
    else:
        out.mkdir(parents=True)
        (out/"cells").mkdir()
        save(out/"manifest.json", frozen)
    scores, ran, reused = [], 0, 0
    for ordinal, (name, row) in enumerate(rows.items()):
        if max_new is not None and ran >= max_new and not (out/"cells"/name).exists():
            break
        metrics, previous = execute_cell(out/"cells", name, frozen, trace, row)
        if previous:
            reused += 1
        else:
            ran += 1
        scores.append(dict(ordinal=ordinal, name=name, **metrics["metrics"]))
    complete = len(scores) == len(rows)
    control = None
    if complete and frozen["config"].get("intervention") is not None:
        control = controlled(out, frozen, trace, rows)
    with (out/"surface.tmp").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(scores[0]))
        writer.writeheader()
        writer.writerows(scores)
    os.replace(out/"surface.tmp", out/"surface.csv")
    viable = [s for s in scores if s["feasible"]]
    best = min((s["p90_e2e_ns"] for s in viable), default=None)
    ties = [s["name"] for s in viable if s["p90_e2e_ns"] == best] if complete else []
    result = dict(status="complete" if complete else "partial", fingerprint=signature(frozen),
                  evaluated=len(scores), total=len(rows), new_cells=ran, reused=reused,
                  eligible=len(viable), objective="min feasible p90 E2E, tie by input order",
                  decision=("partial" if not complete else "optimal" if ties else "infeasible"),
                  ties=ties, selected=ties[0] if ties else None, intervention=control,
                  elapsed_s=time.perf_counter()-start)
    atomic_json(out/"study.json", result)
    return result


def cli(argv):
    parser = argparse.ArgumentParser(prog="servefold study", description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--trace", type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--max-new", type=int)
    try:
        print(json.dumps(study(**vars(parser.parse_args(argv)))))
    except (ValueError, OSError, KeyError, TypeError, RuntimeError) as err:
        parser.error(str(err))
