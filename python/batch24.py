"""One immutable live24 workload, multiple independent physical runs."""
import csv
from itertools import zip_longest
import json
from pathlib import Path
import re
from shutil import copyfile

import live24 as live

SCHEMA = "ServeFold.batch24/1"
RESULT = ("arrival_ns", "dispatch_id", "attempt", "p", "d", "first_ns", "end_ns",
          "result", "ttft_ns", "e2e_ns", "passed")


def validate(plan):
    live.fields(plan, "batch24", "schema base candidates")
    live.need(plan["schema"] == SCHEMA, f"schema: expected {SCHEMA}")
    base = plan["base"]
    live.need(isinstance(base, dict) and not {"override", "compare", "pricing"}.intersection(base),
              "base: expected a live24 workload without override, compare or pricing")
    arms = live.array(plan["candidates"], "candidates")
    live.need(arms, "candidates: empty")
    prior, names = {}, set()
    for i, arm in enumerate(arms):
        at = f"candidates[{i}]"
        live.fields(arm, at, "name", "set freeze_from against")
        name = arm["name"]
        live.need(isinstance(name, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,254}", name)
                  and not re.fullmatch(r"con|prn|aux|nul|com[1-9]|lpt[1-9]", name, re.I)
                  and name.lower() not in names,
                  f"{at}.name: use 1..255 ASCII letters, digits, hyphens or underscores, starting "
                  "with a letter or digit, unique ignoring case and excluding Windows device names")
        changes = arm.get("set", {})
        live.need(isinstance(changes, dict) and not
                  {"requests", "schema", "source", "compare", "pricing", "key_pages"}.intersection(changes),
                  f"{at}.set: only live24 execution settings can change")
        for field in ("freeze_from", "against"):
            if field in arm:
                ref = arm[field]
                live.need(isinstance(ref, str) and ref in prior, f"{at}.{field}: expected an earlier candidate")
                live.need(field != "freeze_from" or "freeze_from" not in prior[ref],
                          f"{at}.freeze_from: expected a live candidate")
        prior[name] = arm
        names.add(name.lower())
    return base, arms


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf8")


def with_section(obj, name, payload):
    """Preserve the original field order and exact compact JSON bytes."""
    return b"{" + b",".join(compact(k) + b":" + (payload if k == name else compact(v))
                             for k, v in obj.items()) + b"}"


class Workload:
    """Encode the common KVT and path suffixes once. No execution state is shared."""
    def __init__(self, root, plan, templates, flow, binary, graph, omit):
        self.kvt = root / "requests.kvt"
        base = plan["base"]
        self.rows, self.graph = base["requests"], graph
        self.section = compact(self.rows)
        head = with_section(base, "requests", self.section)
        (root / "config.json").write_bytes(with_section(plan, "base", head) + b"\n")
        self.paths = [(t["keys"], r) for t, r in zip(templates, flow[1:], strict=True)]
        live.write_input(root, templates, flow, binary, omit_keys=omit, grouped=base.get("key_pages", 1) > 1)
        for t in templates:
            t.pop("pages", None)
        if not omit:
            with (root / "flow.cfg").open("rb") as src:
                src.readline()
                self.suffixes = [line.split(b" ", 2)[2] for line in src]

    def write_config(self, out, c):
        (out / "config.json").write_bytes(with_section(c, "requests", self.section) + b"\n")

    def write(self, out, flow, omit, files):
        if "requests.cfg" in files:
            # Mode 2 reads the batch root, including for frozen arrival controls.
            files["requests.cfg"] = [[2]]
        else:
            copyfile(self.kvt, out / "requests.kvt")
        with (out / "flow.cfg").open("wb") as f:
            f.write((" ".join(map(str, flow[0])) + "\n").encode("ascii"))
            if omit:
                for row in flow[1:]:
                    f.write(f"{row[0]} {row[1]} 0\n".encode("ascii"))
                return
            for row, suffix in zip(flow[1:], self.suffixes, strict=True):
                f.write(f"{row[0]} {row[1]} ".encode("ascii"))
                f.write(suffix)


def milestones(out, graph, logical, attempts):
    dispatch, events = [], {}
    for x, model in zip(attempts["dispatch"], attempts["models"], strict=True):
        name, attempt, j = graph[int(x["id"])]["id"], int(x["attempt"]), int(x["dispatch_id"])
        dispatch.append(dict(id=name, attempt=attempt, dispatch_id=j, arrival_ns=int(x["arrival_ns"]),
                             proposed_p=int(x["proposed_p"]), actual_p=int(x["actual_p"])))
        # A later timeout must not erase an earlier attempt's actual first token.
        row = attempts["physical"][j]
        first = int(row["first_ns"])
        if first >= 0:
            events[name, attempt, "first"] = (first, None)
        # Cancelled rows lack a decode start in compact/full. Never report a
        # difference caused solely by one side omitting that timestamp.
        if int(row.get("finish_ns", -1)) >= 0 and int(row["decode_ns"]) >= 0:
            events[name, attempt, "decode"] = (int(row["decode_ns"]), int(row["d"]))
        events[name, attempt, "model"] = (int(model["finish_ns"]), model["result"])
    compact = "unlock_ns" in attempts["physical"][0]
    source = attempts["physical"].values() if compact else live.read(out / "source.csv")
    for r in source:
        job = dispatch[int(r["dispatch_id" if compact else "id"])]
        for field in ("admit", "select", "reserve", "unlock"):
            at = int(r[field + "_ns"])
            if at >= 0:
                # Destination becomes observable only at selection.
                worker = r["d"] if field in ("select", "reserve") else r["p"]
                events[job["id"], job["attempt"], field] = (at, int(worker))
    for r in logical:
        events[r["id"], r["attempt"], "terminal"] = (r["end_ns"], r["result"])
    return dispatch, events


def first_difference(first, old, new):
    """Match physical milestones by logical attempt, dispatches by sequence."""
    def earliest(a, b):
        return min(x for x in (a, b) if x is not None)

    best = None
    if first:
        at = earliest(*(x["arrival_ns"] if x else None for x in first.values()))
        best = dict(stage="dispatch", time_ns=at, **first)
    for side in (old, new):
        for key in side:
            if side is new and key in old:
                continue
            a, b = old.get(key), new.get(key)
            if key[2] == "decode" and (a is None or b is None):
                continue
            if a == b:
                continue
            at = earliest(a and a[0], b and b[0])
            if best is None or at < best["time_ns"]:
                name, attempt, stage = key
                def describe(item):
                    return item and dict(id=name, attempt=attempt, time_ns=item[0], value=item[1])
                best = dict(stage=stage, time_ns=at, reference=describe(a), candidate=describe(b))
    return best


def differences(writer, arm, against, graph, logical, before, prior, current):
    first = event = None
    if before is not None:
        first = next((dict(reference=a, candidate=b) for a, b in zip_longest(prior[0], current[0])
                      if a != b), None)
        event = first_difference(first, prior[1], current[1])
    ends, missed, changed, slo = {}, [], [], []
    for i, (node, row) in enumerate(zip(graph, logical, strict=True)):
        name = row["id"]
        item = dict(name=arm["name"], against=against, freeze_from=arm.get("freeze_from"), id=name)
        if "freeze_from" in arm:
            ready, state = live.barrier(node, row, ends)
            item.update(frozen_required_ns=ready, frozen_barrier=state)
            if state != "on_time":
                missed.append(name)
        if before is not None:
            ref = before[i]
            if row["arrival_ns"] != ref["arrival_ns"]:
                changed.append(name)
            if row["passed"] != ref["passed"]:
                slo.append(name)
            item.update(("ref_" + key, ref[key]) for key in RESULT)
        item.update((key, row[key]) for key in RESULT)
        writer.writerow(item)
    return dict(against=against, compared=before is not None, first_dispatch_difference=first,
                first_milestone_difference=event,
                changed_arrivals=changed, changed_slo=slo, frozen_barrier_misses=missed)


def run_batch(config, out, *, binary=live.BINARY):
    """Reject malformed plans upfront. Keep each infeasible execution local to its arm."""
    plan = live.read_config(config)
    base, candidates = validate(plan)
    omit = all(a.get("set", {}).get("observability", base.get("observability")) == "requests"
               and a.get("set", {}).get("route", base.get("route", "least")) == "least"
               for a in candidates)
    templates, files, graph = live.prepare(base, omit_keys=omit)
    out, binary = Path(out), Path(binary).resolve()
    out.mkdir(parents=True)
    shared = Workload(out, plan, templates, files["flow.cfg"], binary, graph, omit)
    del templates, files
    records, results, history = {}, {}, {}
    # Keep only anchors used by later controls or comparisons.
    last_use = {}
    for i, arm in enumerate(candidates):
        if i:
            last_use[arm.get("against", candidates[0]["name"])] = i
        if "freeze_from" in arm:
            last_use[arm["freeze_from"]] = i
    fields = ["name", "against", "freeze_from", "id", "frozen_required_ns", "frozen_barrier",
              *("ref_" + k for k in RESULT), *RESULT]
    with (out / "comparison.csv").open("x", newline="", encoding="utf8") as dest:
        writer = csv.DictWriter(dest, fieldnames=fields)
        writer.writeheader()
        for index, arm in enumerate(candidates):
            name = arm["name"]
            folder = out / "arms" / name
            anchor = arm.get("freeze_from")
            against = arm.get("against", candidates[0]["name"] if index else None)
            c = dict(base, **arm.get("set", {}))
            try:
                if anchor is not None:
                    live.need(anchor in results, f"freeze_from: failed candidate {anchor}")
                    c = live.arrivals(c, results[anchor])
                attempts = {}
                summary, logical = live.execute(c, folder, binary=binary, attempts=attempts,
                                                shared_paths=shared.paths, workload=shared)
            except (ValueError, RuntimeError) as exc:
                failure = dict(status="failed", error=str(exc), version=live.VERSION)
                folder.mkdir(parents=True, exist_ok=True)
                live.save(folder / "failure.json", failure)
                records[name] = failure
                continue
            results[name] = logical
            history[name] = milestones(folder, base["requests"], logical, attempts)
            del attempts
            delta = differences(writer, arm, against, base["requests"], logical, results.get(against),
                                history.get(against), history[name])
            records[name] = dict(status="complete", summary=summary, freeze_from=anchor, **delta)
            for target in (name, against, anchor):
                if last_use.get(target, index) == index:
                    results.pop(target, None)
                    history.pop(target, None)
    done = sum(item["status"] == "complete" for item in records.values())
    result = dict(schema=SCHEMA, version=live.VERSION, config_sha256=live.sha(out / "config.json"),
                  status="complete" if done == len(records) else "partial",
                  completed=done, failed=len(records)-done, arms=records)
    live.save(out / "summary.json", result)
    return result
