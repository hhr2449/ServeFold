"""Paired projections for one frozen workload. All signed deltas are treated - control."""
from collections import defaultdict
from agent_input import require
from pair_select import need


def difference(before, after):
    return None if before is None or after is None else after-before


def deltas(a,b):
    return {k:difference(a[k],b[k]) for k in a}


def status(a,b):
    return ("both" if a is not None and b is not None else
            "control_only" if a is not None else "treated_only")


def batches(sequence, field):
    result = defaultdict(list)
    for decision in sequence:
        view = decision["view"]
        item = view if field=="view" else (view["key"],view["attempt"],decision[field])
        result[view["send_ns"]].append(item)
    return result


def earliest(a,b):
    for t in sorted(a.keys() | b.keys()):
        x,y = a.get(t,[]), b.get(t,[])
        if x != y:
            return dict(time_ns=t, control=x, treated=y)
    return None


def frontier(a,b):
    first = {field:earliest(batches(a["sequence"],field),batches(b["sequence"],field))
             for field in ("view","proposed","actual")}
    # cancelled.csv has first_ns but no admission/transfer/decode stamps.
    # Comparing a missing retrospective stamp to its twin would fabricate
    # a physical divergence before cancellation was even requested.
    gaps = {key for key in a["attempts"].keys() & b["attempts"].keys()
            if any(arm["attempts"][key]["result"]=="cancelled" for arm in (a,b))}
    absent = ("admit","reserve","start","ready","decode")
    def common(events):
        if not gaps:
            return events
        return {t:[e for e in batch if e[0] not in absent or (e[1],e[2]) not in gaps]
                for t,batch in events.items()}
    first["events"] = earliest(common(a["events"]),common(b["events"]))
    first["missing_physical_stamps"] = [dict(key=k,attempt=n,fields=absent) for k,n in sorted(gaps)]
    first["worker_views"] = dict(control="recorded" if a["plugin"] else "unavailable",
                                 treated="recorded" if b["plugin"] else "unavailable")
    # An earlier proposal *event* can simply be a shifted arrival. Pair the
    # business attempt separately before calling a worker choice different.
    for field in ("proposed","actual"):
        changes = []
        for k in sorted(a["attempts"].keys() & b["attempts"].keys()):
            x,y = a["attempts"][k],b["attempts"][k]
            if x[field]!=y[field]:
                changes.append(dict(key=k, control_ns=x["arrival_ns"],treated_ns=y["arrival_ns"],
                                    control=x[field],treated=y[field]))
        first_known = min((max(r["control_ns"],r["treated_ns"]) for r in changes), default=None)
        first[field+"_worker_changes"] = [r for r in changes
            if max(r["control_ns"],r["treated_ns"])==first_known]
    return first


def intervention(selection,cut,a,b,first):
    """Reject an unrelated prefix. Same-time events remain a batch, not a guessed sequence."""
    kind = selection["kind"]
    if kind=="override":
        j,ident,attempt = cut
        x,y = a["sequence"],b["sequence"]
        need(x[:j] == y[:j], "another decision changed before the pending override")
        left,right = x[j],y[j]
        v = left["view"]
        need((v["key"],v["id"],v["attempt"]) == (selection["key"],ident,attempt), "cut identity mismatch")
        need(v == right["view"] and left["proposed"]==right["proposed"],
             "target input or proposal already differs at the cut")
        need(left["actual"]==left["proposed"] and right["actual"]==selection["worker"],
             "counterfactual assignments disagree with the requested treatment")
        time = v["send_ns"]
        changed = left["actual"] != right["actual"]
    elif kind=="cancel":
        k = (selection["key"],0)
        need(k in a["attempts"] and k in b["attempts"], "no common first attempt for cancellation")
        time = selection["at_ns"]
        changed = b["attempts"][k]["requested_ns"] == time
        need(a["attempts"][k]["requested_ns"] is None, "control also cancelled")
        need(all(not first[f] or first[f]["time_ns"]>=time for f in ("view","proposed","actual")),
             "policy histories diverged before cancellation")
    else:
        changed = first["actual"] is not None
        time = first["actual"]["time_ns"] if changed else None
    if time is not None:
        need(not first["events"] or first["events"]["time_ns"]>=time,
             "physical projection diverged before the proposed intervention")
    if not changed:
        need(first["events"] is None and first["actual"] is None,
             "physical effects with no corresponding dispatch or cancellation change")
        if kind!="policy":
            need(first["view"] is None and first["proposed"] is None,
                 "decision drift following an ineffective intervention")
    return dict(**selection, effective=changed, boundary_ns=time,
                classification=("changed_action" if changed else
                                "view_only" if first["view"] else "null_intervention"))


def components(node):
    if not node["attempts"]:
        return None
    previous = node["arrival_ns"]
    parts = dict(model_ns=0,model_backoff_ns=0,tool_wait_ns=0,tool_service_ns=0,tool_backoff_ns=0)
    for m in node["attempts"]:
        parts["model_backoff_ns"] += m["arrival_ns"]-previous
        parts["model_ns"] += m["finish_ns"]-m["arrival_ns"]
        previous = m["finish_ns"]
        for t in m["tools"]:
            parts["tool_backoff_ns"] += t["submit_ns"]-previous
            parts["tool_wait_ns"] += t["wait_ns"]
            parts["tool_service_ns"] += t["service_ns"]
            previous = t["end_ns"]
    require(previous==node["end_ns"] and sum(parts.values())==previous-node["arrival_ns"],
            "node elapsed time does not reconcile")
    return parts


def gate(node):
    return dict(arrival_ns=node["arrival_ns"],end_ns=node["end_ns"],result=node["result"],
                declared_parents=node["declared_parents"], parents=node["parents"],
                gate_ns=node["gate_ns"], tied=node["tied_at_close"], last_observed=node["last_observed"],
                blocked_by=[p["key"] for p in node["parents"] if p["required"]!=p["result"]],
                elapsed=components(node))


def downstream(nodes,seeds):
    children = defaultdict(list)
    for k,n in nodes.items():
        for p in n["parents"]:
            children[p["key"]].append(k)
    seen, work = set(seeds), list(seeds)
    while work:
        for child in children[work.pop()]:
            if child not in seen:
                seen.add(child)
                work.append(child)
    return seen


def nodes(a,b,boundary):
    require(a.keys()==b.keys(), "different node registry")
    explicit = set()
    if boundary["effective"] and "key" in boundary:
        explicit.add(boundary["key"])
    elif boundary["kind"]=="policy":
        for k in a:
            for x,y in zip(a[k]["attempts"],b[k]["attempts"]):
                if x["actual"]!=y["actual"]:
                    explicit.add(k)
    scope = downstream(a,explicit)
    output = {}
    for key in a:
        x,y = gate(a[key]),gate(b[key])
        both = x["elapsed"] is not None and y["elapsed"] is not None
        active = ("skipped_both" if x["elapsed"] is None and y["elapsed"] is None
                  else status(x["elapsed"],y["elapsed"]))
        change = dict(arrival_ns=difference(x["arrival_ns"],y["arrival_ns"]),
                      gate_ns=difference(x["gate_ns"],y["gate_ns"]),
                      resolution_ns=y["end_ns"]-x["end_ns"],
                      success_end_ns=(y["end_ns"]-x["end_ns"]
                                      if x["result"]==y["result"]=="success" else None),
                      elapsed=deltas(x["elapsed"],y["elapsed"]) if both else None)
        if both:
            require(change["resolution_ns"]==change["arrival_ns"]+sum(change["elapsed"].values()),
                    f"{key}: delta does not reconcile")
        relation = ("intervention" if key in explicit and boundary["kind"]!="policy" else
                    "assigned_differently" if key in explicit else
                    "dependency_path" if key in scope else "outside_dependency_path")
        output[key] = dict(relation=relation, activity=active, control=x,treated=y,delta=change)
    return output


def paired_attempts(a,b):
    result = []
    for key in sorted(a.keys() | b.keys()):
        x,y = a.get(key),b.get(key)
        change = None
        if x and y:
            change = dict(spans=deltas(x["spans"],y["spans"]), work=deltas(x["work"],y["work"]),
                          finish_ns=y["finish_ns"]-x["finish_ns"], arrival_ns=y["arrival_ns"]-x["arrival_ns"],
                          actual_changed=x["actual"]!=y["actual"], result_changed=x["result"]!=y["result"])
        def show(m):
            if m is None:
                return None
            return {k:v for k,v in m.items() if k!="tools"}
        result.append(dict(key=key[0],attempt=key[1],presence=status(x,y),
                           control=show(x),treated=show(y),delta=change))
    return result


def paired_tools(a,b):
    output = []
    for k in sorted(a.keys() | b.keys()):
        left,right = a.get(k),b.get(k)
        delta = None
        if left and right:
            delta = {field:right[field]-left[field] for field in
                     ("submit_ns","end_ns","wait_ns","service_ns","timeout")}
        output.append(dict(key=k[0],attempt=k[1],tool_attempt=k[2],presence=status(left,right),
                           control=left,treated=right,delta=delta))
    return output


def goal_state(claim,arm):
    root,leaf = (arm["nodes"][claim[k]] for k in ("root","terminal"))
    start = root["arrival_ns"]
    last = root["attempts"][-1]
    model = last["finish_ns"]-start if last["result"]=="success" else None
    delivered = root["result"]==leaf["result"]=="success"
    end = leaf["end_ns"]-start if delivered else None
    return dict(root_result=root["result"], terminal_result=leaf["result"],model_ns=model,
                delivery_ns=end, model_slack_ns=difference(model,claim["model_limit_ns"]),
                delivery_slack_ns=difference(end,claim["end_limit_ns"]),joint_ok=claim["joint_ok"])


def objectives(a,b):
    fields = ("root","terminal","model_limit_ns","end_limit_ns","occurrence")
    ledger = []
    for x,y in zip(a["objectives"],b["objectives"],strict=True):
        require(all(x[f]==y[f] for f in fields), "goal identity or multiplicity changed")
        before,after = goal_state(x,a),goal_state(y,b)
        delta = {f:difference(before[f],after[f]) for f in ("model_ns","delivery_ns","joint_ok")}
        movement = {1:"gain",0:"unchanged",-1:"loss"}[delta["joint_ok"]]
        ledger.append(dict(**{k:x[k] for k in fields},control=before,treated=after,delta=delta,change=movement))
    return dict(count=len(ledger),control=sum(r["control"]["joint_ok"] for r in ledger),
                treated=sum(r["treated"]["joint_ok"] for r in ledger),
                net=sum(r["delta"]["joint_ok"] for r in ledger),
                gains=sum(r["change"]=="gain" for r in ledger), losses=sum(r["change"]=="loss" for r in ledger),
                claims=ledger)


def sample_changes(a,b):
    require(a.keys()==b.keys(), "different sample denominator")
    return dict(count=len(a),control=sum(x["effective"] for x in a.values()),
                treated=sum(y["effective"] for y in b.values()),
                members={k:dict(control=x,treated=b[k],
                       delta={f:difference(x[f],b[k][f]) for f in
                              ("wait_ns","released_ns","effective","generated","attempts","tool_ns")})
                         for k,x in a.items()})


def totals(arm):
    attempts = arm["attempts"].values()
    return dict(dispatches=len(attempts),drained_ns=arm["drained_ns"],
                model_elapsed_sum_ns=sum(x["spans"]["model_ns"] for x in attempts),
                pd_bytes=sum(r["bytes"] for a in attempts for r in a["pd_commands"]),
                verified=sum(x["work"]["verified"] for x in attempts),
                drafted=sum(x["work"]["drafted"] for x in attempts),
                cancelled=sum(x["requested_ns"] is not None for x in attempts),
                model_timeouts=sum(x["result"]=="model_timeout" for x in attempts),
                **{"tool_"+k:v for k,v in arm["tool_bill"].items()})


def report(selection,cut,a,b):
    first = frontier(a,b)
    treatment = intervention(selection,cut,a,b,first)
    control,treated = totals(a),totals(b)
    goals = objectives(a,b)
    members = sample_changes(a["samples"],b["samples"])
    if not treatment["effective"]:
        need(control==treated and a["objectives"]==b["objectives"] and a["samples"]==b["samples"],
             "no-op disagrees with terminal ledger")
    return dict(intervention=treatment, first=first, objectives=goals, samples=members,
                work=dict(control=control,treated=treated,delta=deltas(control,treated)),
                unobserved_windows=dict(control=a["missing_windows"],treated=b["missing_windows"]),
                concurrent_d=dict(control=a["simultaneous"],treated=b["simultaneous"]),
                nodes=nodes(a["nodes"],b["nodes"],treatment),
                attempts=paired_attempts(a["attempts"],b["attempts"]),
                tools=paired_tools(a["tools"],b["tools"]))
