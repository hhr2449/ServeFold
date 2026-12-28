"""Offline attribution and first observed differences for a committed C28 Agent arm."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

from agent_input import require
from agent_graph import graph, scenarios
from objective_audit import audit_tools, index
from outcomes import check_outcomes
from servefold21 import InputIds, Results
from research_api import receipt
from study import digest, part_file, read_json, rows


def bound(root, arm):
    study = read_json(root/"study.json")
    provenance = study["provenance"]
    meta = read_json(root/provenance["agent"])
    run = arm.partition(".")[0]
    cfg = study["runs"][run]
    spec = meta["observation"]["declaration"]
    nodes, observed = graph(meta["observation"], meta["mode"])
    require(nodes == meta["nodes"], "declaration and compiled graph disagree")
    arms = scenarios(spec, nodes)
    require(arms == meta["arms"] and run in arms, "changed intervention registry")
    from agent_graph import registered
    treatment = registered(arms,run,cfg,provenance)
    for field in ("cancel","target","attempt","branch"):
        require(cfg.get(field) == treatment.get(field), f"changed {field} on {run}")
    require(not cfg.get("first_dispatch_id") and not cfg.get("jitter"), "unsupported identity or tool override")
    for field in ("identity","templates","jobs","rules","steps","cluster"):
        name = provenance[field] if field=="identity" else cfg[field]
        require(digest(root/name) == meta["bindings_sha256"][field], f"changed Agent {field}")
    ids = InputIds(root)
    require(len(ids.by_logical) == len(nodes), "changed identity count")
    for n in nodes.values():
        i = n["id"]
        require(ids.logical(i) == i and ids.by_key[i]["kind"] == "seed", f"invalid registry slot {i}")
    return meta, cfg, nodes, observed, treatment


def activation(plan, nodes, names, key):
    n = plan[key]
    i = n["id"]
    row = nodes[i]
    parents = n["parents"]
    expected_parent = plan[parents[0]]["id"] if parents else -1
    require(int(row["parent"]) == expected_parent, f"{key}: primary parent")
    evidence = []
    for j, p in enumerate(parents):
        actual = nodes[plan[p]["id"]]
        wanted = "success" if j else n["when"]
        evidence.append(dict(key=p, required=wanted, result=actual["result"], end_ns=int(actual["end_ns"])))
    open_gate = all(p["required"] == p["result"] for p in evidence)
    ready = max((p["end_ns"] for p in evidence), default=0)
    at = ready+n["clock_ns"] if open_gate else None
    tied = [p["key"] for p in evidence if p["end_ns"] == ready]
    last = names.get(int(row["last_parent"]))
    require((not parents and int(row["last_parent"]) == -1) or last in tied, f"{key}: last parent outside tie")
    if open_gate:
        require(row["result"] != "skipped" and int(row["arrival_ns"]) == at, f"{key}: wrong release")
    else:
        require(row["result"] == "skipped" and int(row["arrival_ns"]) == -1
                and int(row["end_ns"]) == ready, f"{key}: blocked child got work or delay")
    return dict(slot=i, parents=evidence, last_observed=last, tied_at_close=tied,
                gate_ns=ready if evidence else None, arrival_ns=at, result=row["result"],
                end_ns=int(row["end_ns"]), attempts=[])


def objectives(path, spec, facts):
    """Native fixed-root SLOs. Agent plans have no best-of replacement."""
    occurrences = defaultdict(int)
    ledger = []
    for claim, row in zip(spec.get("objectives", []), rows(path,"slo"), strict=True):
        i, t = claim["root"], claim["terminal"]
        early, due = claim["model_ns"], claim["end_ns"]
        root, leaf = facts[i], facts[t]
        key = (i,t,early,due)
        occurrence = occurrences[key]
        occurrences[key] += 1
        start = root["arrival_ns"]
        model = root["attempts"][-1]
        finish = model["finish_ns"] if model["result"] == "success" else -1
        ok = (finish >= 0 and finish-start <= early and root["result"] == "success"
              and leaf["result"] == "success" and leaf["end_ns"]-start <= due)
        require(tuple(int(row[f]) for f in ("root","terminal","model_limit_ns","end_limit_ns",
                  "start_ns","model_finish_ns","end_ns","joint_ok")) ==
                (root["slot"],leaf["slot"],early,due,start,finish,leaf["end_ns"],int(ok)),
                f"objective mismatch {key}/{occurrence}")
        ledger.append(dict(root=i, terminal=t, model_limit_ns=early, end_limit_ns=due,
                           occurrence=occurrence, joint_ok=int(ok)))
    return dict(count=len(ledger), joint_ok=sum(r["joint_ok"] for r in ledger), ledger=ledger)


def observation_delta(obs, facts):
    # No observed finish means no timestamp for the output count. Missing
    # attempts can be unvisited alternative branches; never score them as zero.
    differences, undated, unmatched = [], [], []
    for key, source in obs.items():
        attempts = facts[key]["attempts"]
        for a in sorted(set(source) | set(range(len(attempts)))):
            row = source.get(a)
            if row is None or a >= len(attempts):
                unmatched.append(dict(key=key, attempt=a, side="native_only" if row is None else "source_only"))
                continue
            actual = attempts[a]
            for field, output in (("arrival_ns","arrival_ns"),("finish_ns","finish_ns"),("output","generated")):
                observed = row[field]
                if observed is None or observed == actual[output]:
                    continue
                difference = dict(key=key, attempt=a, field=field, observed=observed, native=actual[output])
                if field == "output" and row["finish_ns"] is None:
                    undated.append(difference)
                else:
                    # A missing event is visible at the earlier boundary. A
                    # length mismatch needs both terminal counts to be public.
                    difference["time_ns"] = (max(row["finish_ns"], actual["finish_ns"]) if field=="output"
                                             else min(observed, actual[output]))
                    differences.append(difference)
    first = min((d["time_ns"] for d in differences), default=None)
    return dict(first_timed_ns=first, first_timed=[d for d in differences if d["time_ns"] == first],
                undated=undated, unmatched=unmatched)


def read_arm(directory, arm):
    root = Path(directory).resolve()
    results = Results(root)
    path = results.arm(arm)
    require(not part_file(path,"selection").is_file(), "Agent evidence requires full detail")
    meta, cfg, plan, obs, treatment = bound(root, arm)
    spec = meta["observation"]["declaration"]
    labels = {n["id"]:key for key,n in plan.items()}
    nodes = index(rows(path,"nodes"),"id")
    require(nodes.keys() == labels.keys(), "missing or extra terminal node")
    facts = {k:activation(plan,nodes,labels,k) for k in plan}
    dispatch = index(rows(path,"dispatches"),"dispatch_id")
    models = index(rows(path,"models"),"dispatch_id")
    decisions = index(rows(path,"decisions"),"dispatch_id")
    cancelled = index(rows(path,"cancelled"),"id")
    requests = index(rows(path,"requests"),"id")
    indexed = dict(dispatches=dispatch, models=models, decisions=decisions,
                   requests=requests, cancelled=cancelled)
    def table(name):
        return indexed[name].values() if name in indexed else rows(path,name)
    overrides = check_outcomes(table, len(dispatch), True)
    expected = []
    if "target" in treatment and arm.endswith(".changed"):
        target, worker = treatment["target"]
        expected.append((target,treatment["attempt"],worker))
    require(overrides == expected, "override did not match requested assignment")
    trace = defaultdict(list)
    policy = defaultdict(list)
    views = defaultdict(list)
    for row in rows(path,"pool"):
        j = int(row["dispatch_id"])
        n = plan[labels[int(dispatch[j]["id"])]]
        require((int(row["tenant"]),int(row["model"])) == (n["tenant"],n["model"]),
                f"pool domain mismatch at dispatch {j}")
        views[j].append((int(row["worker"]),int(row["unfinished"])))
    plugin = bool(cfg.get("online") and cfg["online"][0].startswith("so21:"))
    require(views.keys() == (dispatch.keys() if plugin else set()), "missing or unexpected plugin views")
    def event(t, *parts):
        trace[int(t)].append(parts)

    last = {}
    calls = []
    for j in range(len(dispatch)):
        d, m, q = dispatch[j], models[j], decisions[j]
        i, a = int(d["id"]), int(d["attempt"])
        key = labels[i]
        n, node = plan[key], facts[key]
        at, end = int(m["arrival_ns"]), int(m["finish_ns"])
        proposed, actual = int(d["proposed_p"]), int(d["actual_p"])
        require((int(d["arrival_ns"]),int(q["send_ns"]),int(d["prompt"])) == (at,at,n["prompt"])
                and (int(q["proposed_instance"]),int(q["actual_instance"])) == (proposed,actual),
                f"{key}/{a}: dispatch and proposal differ")
        require(a == len(node["attempts"]) and a <= n["retry"]["max_retries"], f"{key}/{a}: attempts")
        expected = node["arrival_ns"]
        if a:
            previous = node["attempts"][-1]
            require(previous["result"] in ("model_timeout","model_failure"), f"{key}/{a}: retry cause")
            expected = previous["finish_ns"]+n["retry"]["backoff_ns"]
        require(expected == at and end >= at, f"{key}/{a}: attempt start or end")
        limit = n["retry"]["timeout_ns"]
        if m["result"] != "cancelled":
            require((m["result"]=="model_timeout") == (limit>=0 and end-at>limit), f"{key}/{a}: timeout")
        terminal = cancelled[j] if j in cancelled else requests[j]
        require(int(terminal["p"]) == actual, f"{key}/{a}: physical worker")
        source = obs[key].get(a)
        attempt = dict(attempt=a, dispatch_id=j, key=key, callback_key=i,
                       source_row=source["row"] if source else None, arrival_ns=at, finish_ns=end,
                       observation=source,
                       proposed_p=proposed, actual_p=actual, action=d["action"],
                       result=m["result"], generated=int(m["generated"]), tools=[], cancellation=None)
        if meta["mode"] == "replay" and m["result"] == "success":
            require(attempt["generated"] == source["output"], f"{key}/{a}: replay length")
        if j in cancelled:
            requested = int(terminal["requested_ns"])
            require(a == 0 and treatment.get("cancel") == [[i, requested]] and at < requested <= end,
                    f"{key}/{a}: unexpected cancellation")
            attempt["cancellation"] = dict(requested_ns=requested, released_ns=end)
            event(requested, "cancel", key, a)
        # Record the assigned P only after the proposal. Preserve within-time
        # proposal order, but do not compare physical row numbers across arms.
        offered = views.get(j)
        if offered:
            workers = dict(offered)
            require(len(workers) == len(offered) and proposed in workers and actual in workers,
                    f"{key}/{a}: invalid plugin assignment")
        policy[at].append(dict(key=key, attempt=a, callback_key=i, sample_ns=int(q["sample_ns"]),
                               prompt=n["prompt"], tenant=n["tenant"], model=n["model"],
                               workers=offered, proposed=proposed, actual=actual))
        event(at,"dispatch",key,a,proposed,actual)
        first = int(terminal["first_ns"])
        if first >= 0 and attempt["generated"]:
            event(first,"first",key,a)
        event(end,"model",key,a,m["result"],attempt["generated"])
        node["attempts"].append(attempt)
        calls.append(attempt)
        last[i] = m

    for key, n in plan.items():
        i = n["id"]
        node = facts[key]
        require((i in last) == (node["arrival_ns"] is not None), f"{key}: activation/dispatch mismatch")
        if i in last:
            m = last[i]
            if m["result"] in ("model_timeout","model_failure"):
                require(int(m["attempt"]) == n["retry"]["max_retries"], f"{key}: retry not consumed")
            if not n["tools"] or m["result"] != "success":
                require((m["result"],int(m["finish_ns"])) == (node["result"],node["end_ns"]),
                        f"{key}: terminal mismatch")
        if node["gate_ns"] is not None:
            event(node["gate_ns"],"gate",key,tuple(node["tied_at_close"]),node["arrival_ns"] is not None)
        event(node["end_ns"],"terminal",key,node["result"])

    tool_rules = [[n["id"],t["server"],t["duration_ns"],t["timeout_ns"],t["backoff_ns"]]
                  for n in plan.values() for t in n["tools"]]
    tools = audit_tools(path, {"tool":tool_rules}, root/cfg["steps"], last, nodes, False)
    for r in rows(path,"tools"):
        key, a, b = labels[int(r["id"])], int(r["attempt"]), int(r["tool_attempt"])
        tool = {field:int(value) for field,value in r.items() if field not in ("id","attempt")}
        facts[key]["attempts"][a]["tools"].append(tool)
        event(tool["submit_ns"],"tool_submit",key,a,b,tool["server"])
        event(tool["end_ns"],"tool_return",key,a,b,tool["timeout"])
    for r in rows(path,"staged"):
        attempt = calls[int(r["dispatch_id"])]
        event(r["time_ns"],"stage",attempt["key"],attempt["attempt"],int(r["step"]),int(r["d"]),int(r["granted"]))
    for r in rows(path,"steps"):
        attempt = calls[int(r["dispatch_id"])]
        require((labels[int(r["id"])],int(r["attempt"])) == (attempt["key"],attempt["attempt"]),
                "retirement attributed to another attempt")
        event(r["time_ns"],"retire",attempt["key"],attempt["attempt"],
              *(int(r[f]) for f in ("step","granted","accepted","corrected","emitted","terminal","cancelled")))

    binding = None
    if "target" in treatment:
        i,worker = treatment["target"]
        key, a = labels[i], treatment["attempt"]
        require(a < len(facts[key]["attempts"]), f"{key}/{a}: target never dispatched")
        target = facts[key]["attempts"][a]
        changed = arm.endswith(".changed")
        require(arm.endswith((".base",".changed")) and target["actual_p"] ==
                (worker if changed else target["proposed_p"]), "intervention not applied to requested attempt")
        binding = dict(key=key, attempt=a, dispatch_id=target["dispatch_id"], worker=worker,
                       applied=changed, changed=target["actual_p"] != target["proposed_p"])
    elif "cancel" in treatment:
        (i, at), = treatment["cancel"]
        key = labels[i]
        require(facts[key]["attempts"], f"{key}: cancellation target never dispatched")
        target = facts[key]["attempts"][0]
        require(target["cancellation"] or target["finish_ns"] < at, "missing live cancellation")
        binding = dict(key=key, attempt=0, dispatch_id=target["dispatch_id"], requested_ns=at,
                       applied=target["cancellation"] is not None)
    return dict(**receipt(results),arm=arm, mode=meta["mode"], scope=spec["scope"], namespace=spec["namespace"],
                key_columns=spec["keys"], unit=spec["unit"], row_roots=spec.get("row_roots",False),
                source_sha256=meta["observation"]["sha256"], builder_sha256=meta["builder_sha256"],
                declaration_sha256=meta["observation"]["declaration_sha256"],
                reader_sha256=digest(Path(__file__)),
                registry=[[n["key"],n.get("match")] for n in spec["slots"]],
                nodes=facts, tools=tools, intervention=binding,
                objectives=objectives(path, spec, facts), observation_delta=observation_delta(obs, facts),
                policy=dict(policy), events={t:sorted(batch) for t,batch in trace.items()})


def first_difference(left, right):
    require((left["package_id"],left["binary_sha256"]) ==
            (right["package_id"],right["binary_sha256"]), "different C28 build or profile")
    require(all(left[k]==right[k] for k in ("namespace","scope","key_columns","unit","row_roots")),
            "incompatible source identity domains")
    if left["scope"] == "snapshot":
        require(left["source_sha256"] == right["source_sha256"], "snapshot keys cannot cross extracts")
    n = min(len(left["registry"]),len(right["registry"]))
    require(left["registry"][:n] == right["registry"][:n], "registry renumbered or rebound")
    def earliest(field):
        a,b = left[field],right[field]
        for t in sorted(a.keys() | b.keys(), key=int):
            if a.get(t) != b.get(t):
                return dict(time_ns=int(t), left=a.get(t,[]), right=b.get(t,[]))
        return None
    return dict(policy=earliest("policy"), events=earliest("events"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory")
    cli.add_argument("arm")
    cli.add_argument("--compare", nargs=2, metavar=("DIRECTORY","ARM"))
    args = cli.parse_args()
    result = read_arm(args.directory,args.arm)
    if args.compare:
        result = first_difference(result,read_arm(*args.compare))
    print(json.dumps(result, ensure_ascii=False, indent=2))
