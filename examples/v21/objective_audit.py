"""Per-objective accounting for full-detail stable mixed studies, entirely offline.

Reads one committed C28 arm via its SDK. Does not invoke the simulator.
"""
import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

from servefold21 import Results
from stable_input import InputIds
from study import part_file, rows


def require(ok, message):
    if not ok:
        raise ValueError(message)


def index(items, *fields):
    out = {}
    for row in items:
        key = tuple(int(row[f]) for f in fields)
        if len(key) == 1:
            key = key[0]
        require(key not in out, f"duplicate {fields} {key}")
        out[key] = row
    return out


def audit_tools(path, rules, steps, last, nodes, jitter):
    # tools.csv is in submission order, including timeouts before service.
    plans = defaultdict(list)
    for i, server, duration, limit, backoff in rules["tool"]:
        plans[int(i)].append(tuple(map(int, (server, duration, limit, backoff))))
    pending = {i: (0, int(last[i]["finish_ns"])) for i in plans
               if i in last and last[i]["result"] == "success"}
    replies = {}
    with steps.open(encoding="ascii") as source:
        for line in source:
            if line.startswith("response "):
                i, a, b, *tokens = map(int, line.split()[1:])
                replies[i, a, b] = tokens
    visible = {}
    tail = defaultdict(int)
    service = waits = timeouts = count = 0
    for call in rows(path, "tools"):
        i, a, b = (int(call[k]) for k in ("id", "attempt", "tool_attempt"))
        submitted = int(call["submit_ns"])
        require(pending.get(i) == (b, submitted) and int(last[i]["attempt"]) == a,
                f"tool submit {i}/{a}/{b}")
        server, duration, limit, _ = plans[i][b]
        demand = int(call["requested_ns"])
        require(jitter or duration == demand, f"tool demand {i}/{b}")
        start = max(submitted, tail[server])
        expired = limit >= 0 and (start >= submitted + limit or start + demand > submitted + limit)
        end = submitted + limit if expired else start + demand
        work = max(0, end-start)
        wait = end-submitted-work
        require(tuple(int(call[k]) for k in ("server","start_ns","end_ns","wait_ns","service_ns","timeout"))
                == (server, start if work else -1, end, wait, work, int(expired)), f"tool queue {i}/{b}")
        if work:
            tail[server] = end
        count += 1
        waits += wait
        service += work
        timeouts += int(expired)
        if expired and b+1 < len(plans[i]):
            pending[i] = (b+1, end+plans[i][b+1][3])
            continue
        del pending[i]
        require(int(nodes[i]["end_ns"]) == end and
                nodes[i]["result"] == ("tool_timeout" if expired else "success"), f"tool end {i}")
        if not expired and (i,a,b) in replies:
            visible[i,a,b] = (end, int(last[i]["dispatch_id"]), replies[i,a,b])
    actual = index(rows(path, "responses"), "id", "attempt", "tool_attempt")
    require(not pending and actual.keys() == visible.keys(), "missing tool call or wrong response visibility")
    for key, row in actual.items():
        at, dispatch, labels = visible[key]
        require((int(row["time_ns"]), int(row["dispatch_id"]), int(row["count"])) ==
                (at, dispatch, len(labels)) and list(map(int, row["tokens"].split())) == labels,
                f"tool response {key}")
    return dict(calls=count, timeouts=timeouts, wait_ns=waits, service_ns=service, replies=len(visible))


def audit(directory, arm, minimum=9):
    path = Results(directory).arm(arm)
    require(not part_file(path, "selection").is_file(), "audit requires full rows")
    root = Path(directory)
    ids = InputIds(root)
    spec = json.loads((root/"study.json").read_text(encoding="utf-8"))
    cfg = spec["runs"][arm.partition(".")[0]]
    meta = json.loads((root/spec["provenance"]["source"]).read_text(encoding="utf-8"))
    limit = meta["external_slo"]["limit_ns"]
    require(meta["mix"] and limit is not None, "expected mixed input with fixed external SLO")
    rules = defaultdict(list)
    for line in (root/cfg["rules"]).read_text(encoding="ascii").splitlines()[1:]:
        kind, *fields = line.split()
        rules[kind].append(fields)
    require(rules["stable-input"] == [[str(meta["base_requests"])]], "unstable input layout")
    nodes = index(rows(path, "nodes"), "id")
    require(nodes.keys() == ids.by_logical.keys(), "nodes must include skipped keys")
    jobs = {}
    with (root/cfg["jobs"]).open(encoding="ascii") as f:
        next(f)
        for line in f:
            i, parent, delay, _, _ = map(int, line.split())
            require(parent == int(nodes[i]["parent"]), f"primary edge {i}")
            jobs[i] = (parent, delay)
    with (root/spec["provenance"]["observed"]).open(encoding="utf-8", newline="") as f:
        observed = index(csv.DictReader(f), "id")
    require(observed.keys() == {ids.logical(k) for k in ids.sources.values()}, "external identity set")
    for i, source in observed.items():
        ref = ids.by_key[ids.by_logical[i]]
        require((source["source_id"], source["source_row"]) == (ref["source_id"], ref["source_row"])
                and int(source["arrival_ns"]) == int(nodes[i]["arrival_ns"]), f"source binding {i}")
    attempts = index(rows(path, "models"), "id", "attempt")
    dispatch = index(rows(path, "dispatches"), "dispatch_id")
    require(dispatch.keys() == set(range(len(attempts))), "physical dispatch sequence")
    retry = {int(i): (int(t), int(n), int(backoff)) for i,t,n,backoff in rules["retry"]}
    last = {}
    for (i, a), m in sorted(attempts.items()):
        j = int(m["dispatch_id"])
        d = dispatch[j]
        require(all(m[f] == d[f] for f in ("id", "attempt", "arrival_ns")),
                f"dispatch {j} model identity")
        at = int(m["arrival_ns"])
        if a == 0:
            require(at == int(nodes[i]["arrival_ns"]), f"first arrival {i}")
        else:
            prev = attempts[i, a-1]
            _, n, wait = retry[i]
            require(a <= n and prev["result"] in ("model_failure", "model_timeout")
                    and at == int(prev["finish_ns"]) + wait, f"retry edge {i}/{a}")
        last[i] = m
    for i, node in nodes.items():
        require((i in last) == (node["result"] != "skipped"), f"spurious or missing dispatch {i}")
    tools = audit_tools(path, rules, root/cfg["steps"], last, nodes, bool(cfg.get("jitter")))
    for child, condition in rules["when"]:
        i = int(child)
        parent = int(nodes[i]["parent"])
        # In the exported profiles 'when' is an ordinary single-parent edge.
        require(all(int(c) != i for _, c in rules["edge"])
                and all(int(s) != i for s, _, _ in rules["sample"]), "unsupported conditional join")
        require((i in last) == (nodes[parent]["result"] == condition), f"condition {i}")
        if i in last:
            require(int(nodes[i]["arrival_ns"]) == int(nodes[parent]["end_ns"]) + jobs[i][1],
                    f"conditional arrival {i}")
    require(len(rules["follow"]) == len(ids.children), "follow count changed")
    for key, item in ids.by_key.items():
        if item["kind"] != "follow":
            continue
        i = ids.logical(key)
        parent = ids.logical(int(item["parent_key"]))
        parent_rule, delay, _, _, _, threshold = map(int, rules["follow"][key-meta["base_requests"]])
        require(parent_rule == parent == int(nodes[i]["parent"]), f"follow parent {key}")
        expected = nodes[parent]["result"] == "success" and (
            not threshold or int(last[parent]["generated"]) < threshold)
        require((i in last) == expected, f"follow gate {key}")
        if expected:
            require(int(nodes[i]["arrival_ns"]) == int(nodes[parent]["end_ns"]) + delay,
                    f"follow arrival {key}")

    best = {int(i) for i, in rules["best"]}
    score = {int(i): int(value) for i,value in rules["score"]}
    slo = list(rows(path, "slo"))
    declared = [tuple(map(int, fields)) for fields in rules["slo"]]
    fields = ("root","terminal","model_limit_ns","end_limit_ns")
    require([tuple(int(r[k]) for k in fields) for r in slo] == declared,
            "objective membership, order or multiplicity changed")
    external = {ids.logical(key) for key in ids.sources.values()}
    require(len(external) == meta["count"] and
            sorted(s for s in declared if s[0] in external) ==
            [(i,i,limit,limit) for i in sorted(external)], "external deadline or count")
    ledger = []
    occurrences = defaultdict(int)
    for item,reported in zip(declared,slo):
        i,t,early,due = item
        occurrence = occurrences[item]
        occurrences[item] += 1
        start = int(nodes[i]["arrival_ns"])
        leaf = nodes[t]

        def passed(candidate):
            return (candidate >= 0 and nodes[candidate]["result"] == "success"
                    and last[candidate]["result"] == "success"
                    and int(last[candidate]["finish_ns"]) - start <= early
                    and leaf["result"] == "success" and int(leaf["end_ns"]) - start <= due)

        fixed = passed(i)
        finish = int(last[i]["finish_ns"]) if i in last and last[i]["result"]=="success" else -1
        end = int(leaf["end_ns"])
        model_ok = finish>=0 and finish-start<=early
        end_ok = nodes[i]["result"]==leaf["result"]=="success" and end-start<=due
        require(tuple(int(reported[k]) for k in
                      ("start_ns","model_finish_ns","end_ns","model_ok","end_ok","joint_ok")) ==
                (start,finish,end,int(model_ok),int(end_ok),int(fixed)), f"fixed objective {i}/{t}")
        chosen = i
        if t in best:
            parents = {int(leaf["parent"])} | {int(p) for p,c in rules["edge"] if int(c) == t}
            usable = [p for p in parents if nodes[p]["result"] == "success"]
            chosen = min(usable, default=-1, key=lambda p: (
                -score.get(p,0), int(nodes[p]["end_ns"]), p))
            require(int(leaf["winner"]) == chosen and (t in last) == (chosen >= 0),
                    f"candidate selection {t}")
            if chosen >= 0:
                require(start <= int(nodes[chosen]["arrival_ns"]) and
                        max(int(nodes[p]["end_ns"]) for p in parents) <= int(leaf["arrival_ns"]),
                        f"candidate clocks {t}")
        group = passed(chosen)
        qualified = group and (t not in best or score.get(chosen,0) >= minimum)
        credited = last.get(chosen) if chosen>=0 else None
        ledger.append(dict(root=i,terminal=t,model_limit_ns=early,end_limit_ns=due,
                           occurrence=occurrence, start_ns=start, winner=chosen if t in best else None,
                           attempt=credited["attempt"] if credited else "",
                           dispatch_id=credited["dispatch_id"] if credited else "",
                           root_key=ids.by_logical[i], terminal_key=ids.by_logical[t],
                           source_id=ids.by_key[ids.by_logical[i]]["source_id"],
                           best=t in best, credited_key=ids.by_logical.get(chosen),
                           fixed=int(fixed), group=int(group), qualified=int(qualified)))

    samples = index(rows(path, "samples"), "id")
    (mode, cutoff, version), = rules["waves"]
    require(mode in ("mixed-async","mixed-barrier"), "expected mixed samples")
    members = {int(i):(int(g),int(v)) for i,g,v in rules["sample"]}
    require(samples.keys() == members.keys() and len(members) == len(rules["sample"]),
            "sample membership changed")
    groups = defaultdict(list)
    for i, (g, _) in members.items():
        groups[g].append(i)
    closed = {g:max(int(nodes[p]["end_ns"]) for p in peers) for g,peers in groups.items()}
    failed = {g for g,peers in groups.items() if any(nodes[p]["result"] != "success" for p in peers)}
    complete = {i for i in members if nodes[i]["result"] == "success"
                and int(nodes[i]["end_ns"]) <= int(cutoff)}
    blocked = {g for i,(g,_) in members.items() if i not in complete}
    effective = []
    for i,(g,v) in members.items():
        # Admission waits on actual outcomes. The accounting cutoff can be
        # earlier than admission and must not suppress later real work.
        parent, delay = jobs[i]
        if parent in members:
            parent_group = members[parent][0]
            sync = mode == "mixed-barrier"
            admit = parent_group not in failed if sync else nodes[parent]["result"] == "success"
            ready = closed[parent_group] if sync else int(nodes[parent]["end_ns"])
            require((i in last) == admit and (not admit or int(nodes[i]["arrival_ns"]) == ready+delay),
                    f"sample admission {i}")
        usable = i in complete and (mode == "mixed-async" or g not in blocked)
        end = int(nodes[i]["end_ns"])
        release = (closed[g] if mode == "mixed-barrier" else end) if usable else -1
        wait = min(int(cutoff), closed[g])-end if mode == "mixed-barrier" and i in complete else 0
        ok = usable and v == int(version)
        require(tuple(int(samples[i][k]) for k in
                      ("group","policy","cutoff_ns","released_ns","wait_ns","effective"))
                == (g,v,int(cutoff),release,wait,int(ok)), f"sample {i}")
        if ok:
            effective.append(ids.by_logical[i])
    fields = ("fixed","group","qualified")
    return dict(arm=arm, minimum=minimum, objectives=len(ledger),
                totals={k:sum(r[k] for r in ledger) for k in fields},
                best_objectives=sum(r["best"] for r in ledger),
                best_totals={k:sum(r[k] for r in ledger if r["best"]) for k in fields},
                samples=len(samples), effective_keys=effective, dispatches=len(dispatch),
                tools=tools, ledger=ledger)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("arm")
    parser.add_argument("--minimum", type=int, default=9)
    args = parser.parse_args()
    print(json.dumps(audit(args.directory, args.arm, args.minimum), ensure_ascii=False, indent=2))
