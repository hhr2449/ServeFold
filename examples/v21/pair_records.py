"""Read a committed, full-detail C03 arm into a small keyed evidence projection."""
from bisect import bisect_right
from collections import defaultdict

from agent_input import require
from agent_evidence import activation, bound, objectives
from objective_audit import audit_tools, index
from outcomes import check_outcomes
from pair_inputs import waves
from pair_select import identity, need
from study import digest, part_file, read_json, rows


def context(root):
    spec = read_json(root/"study.json")
    provenance = spec["provenance"]
    registry = identity(root, provenance)
    # Registry anchor only. The actual control remains this override's own base.
    reference = registry.get("reference_run","local")
    meta, local, plan, obs, _ = bound(root, reference)
    require(registry["ids"] == {k:n["id"] for k,n in plan.items()}, "business registry changed")
    declaration = meta["observation"]["declaration"]
    require((registry["namespace"],registry["scope"]) == (declaration["namespace"],declaration["scope"]),
            "identity namespace changed")
    if "pair" in provenance:
        require(digest(root/provenance["pair"]) == meta["pair_sha256"], "changed pairing registry")
    else:
        require("pair_sha256" not in meta, "missing pairing registry")
    definition = registry.get("waves")
    expected, expanded = waves(plan, definition)
    with (root/local["rules"]).open(encoding="ascii") as src:
        actual = [line.strip() for line in src if line.split()[:1] in (["sample"],["waves"])]
    require(actual == expected, "wave schedule differs from frozen registry")
    return dict(spec=spec, meta=meta, plan=plan, expanded=expanded, obs=obs, registry=registry,
                declaration=declaration, local=local, waves=definition)


def verify_config(ctx, arm):
    label,_,part = arm.partition(".")
    cfg = ctx["spec"]["runs"][label]
    local = ctx["local"]
    for field in ("rules","steps","jobs","templates","cluster"):
        need(cfg[field] == local[field], f"{label} changed bound {field}")
    need(not any(cfg.get(k) for k in ("select_output","first_dispatch_id","jitter")),
         "unsupported projection, tool jitter or alias mode")
    if label in ctx["meta"]["arms"]:
        from agent_graph import registered
        declared = registered(ctx["meta"]["arms"],label,cfg,ctx["spec"]["provenance"])
        for field in ("target","attempt","branch","cancel"):
            need(cfg.get(field) == declared.get(field), f"{label}: changed declared {field}")
    else:
        need(label in ctx["registry"].get("policies",()),
             f"{label}: missing policy in the frozen Agent controls")
        need(not any(k in cfg for k in ("target","attempt","branch","cancel")) and "online" in cfg,
             f"{label} is not a declared independent routing policy")
    need(bool(part) == bool(cfg.get("branch")), "inconsistent run/arm type")
    return cfg


def optional(value):
    return int(value) if value not in (None,"","-1") else None


def intervals(physical, arrival, finish):
    p = {k:optional(physical.get(k+"_ns")) for k in ("admit","first","reserve","start","ready","decode")}
    p.update(arrival=arrival, finish=finish)
    durations = {"model_ns":finish-arrival}
    for a,b,label in (("arrival","admit","p_queue"),("admit","first","prefill"),
                      ("arrival","first","ttft"),("first","reserve","to_reserve"),
                      ("reserve","start","to_start"),("start","ready","transfer"),
                      ("ready","decode","d_queue"),("decode","finish","decode_span"),
                      ("first","finish","after_first")):
        present = p[a] is not None and p[b] is not None
        durations[label+"_ns"] = p[b]-p[a] if present else None
    return p,durations


def service_overlaps(calls):
    # Services on a single modeled tool server do not overlap. Index by end
    # to include every occupied segment of a wait, even a clipped timeout.
    servers = defaultdict(list)
    for key,call in calls.items():
        if call["service_ns"]:
            servers[call["server"]].append((call["end_ns"],call["start_ns"],key))
    for values in servers.values():
        values.sort()
    for key,call in calls.items():
        start = call["submit_ns"]
        stop = start+call["wait_ns"]
        spans = servers[call["server"]]
        j = bisect_right(spans, start, key=lambda item:item[0])
        covered = []
        while j < len(spans) and spans[j][1] < stop:
            end,begin,owner = spans[j]
            amount = min(end,stop)-max(begin,start)
            if amount > 0:
                covered.append(dict(owner=owner, overlap_ns=amount))
            j += 1
        require(sum(s["overlap_ns"] for s in covered) == call["wait_ns"], f"tool wait gap at {key}")
        call["wait_coverage"] = covered


def occupancy(attempts):
    """Report intersecting stage windows. They need not be exclusive busy spans."""
    missing = {}
    for stage,worker,wait,service in (("P","actual",("arrival","admit"),("admit","first")),
                                       ("D","d",("ready","decode"),("decode","finish"))):
        timeline = defaultdict(list)
        missing[stage] = []
        for key,item in attempts.items():
            stamps = item["clock"]
            item.setdefault("peer_windows",{})[stage] = []
            if item[worker] is None or any(stamps[name] is None for name in service):
                if item["requested_ns"] is not None or item[worker] is not None:
                    missing[stage].append(key)
            if item[worker] is None:
                continue
            for kind,(a,b) in enumerate((service,wait)):
                start,end = stamps[a],stamps[b]
                if start is None or end is None:
                    continue
                require(end>=start, f"reversed {stage} interval for {key}")
                if start < end:
                    clock = timeline[item[worker]]
                    clock.append((start,1,kind,key,end))
                    clock.append((end,0,kind,key,end))
        for clock in timeline.values():
            # Half-open windows: release all ends before starts at a tie.
            active = ({},{})
            for t,begin,kind,key,end in sorted(clock):
                if not begin:
                    del active[kind][key]
                    continue
                for other,stop in active[1-kind].items():
                    waiter,owner = (key,other) if kind else (other,key)
                    attempts[waiter]["peer_windows"][stage].append(
                        dict(peer=owner, from_ns=t, until_ns=min(stop,end)))
                active[kind][key] = end
    return missing


def samples(path, ctx, facts):
    definition = ctx["waves"]
    actual = index(rows(path,"samples"),"id")
    if not definition:
        require(not actual, "unexpected sample evidence")
        return {}
    members = definition["members"]
    cutoff, version = definition["cutoff_ns"], definition["version"]
    barrier = definition["mode"]=="mixed-barrier"
    require(actual.keys() == {facts[k]["slot"] for k in members}, "missing or extra sample")
    groups = defaultdict(list)
    for k,m in members.items():
        groups[m["group"]].append(k)
    closed = {g:max(facts[k]["end_ns"] for k in keys) for g,keys in groups.items()}
    state = {k:facts[k]["result"] if facts[k]["end_ns"]<=cutoff else "pending" for k in members}
    blocked = {g:[k for k in keys if state[k]!="success"] for g,keys in groups.items()}
    table = {}
    for k,m in members.items():
        g = m["group"]
        n = facts[k]
        row = actual[n["slot"]]
        success = state[k]=="success"
        available = success and (not barrier or not blocked[g])
        effective = available and m["policy"] == version
        wait = min(cutoff,closed[g])-n["end_ns"] if barrier and success else 0
        release = (closed[g] if barrier else n["end_ns"]) if available else None
        attempts = n["attempts"]
        generated = sum(a["generated"] for a in attempts)
        tool_ns = sum(t["service_ns"] for a in attempts for t in a["tools"])
        require((row["at_cutoff"],optional(row["released_ns"])) == (state[k],release)
                and tuple(int(row[f]) for f in ("group","policy","cutoff_ns","wait_ns","effective",
                                                "attempts","generated","tool_ns")) ==
                (g,m["policy"],cutoff,wait,int(effective),len(attempts),generated,tool_ns), f"sample {k}")
        table[k] = dict(group=g, policy=m["policy"], cutoff_ns=cutoff, at_cutoff=state[k],
                        blocked_by=blocked[g] if barrier else [], group_end_ns=closed[g],
                        wait_ns=wait, released_ns=release, effective=int(effective),
                        attempts=len(attempts), generated=generated, tool_ns=tool_ns)
    return table


def read(root, ctx, path, arm, cut):
    cfg = verify_config(ctx,arm)
    plan = ctx["plan"]
    labels = {n["id"]:k for k,n in plan.items()}
    nodes = index(rows(path,"nodes"),"id")
    require(nodes.keys() == labels.keys(), "missing or extra node")
    facts = {k:activation(ctx["expanded"],nodes,labels,k) for k in plan}
    for k,n in facts.items():
        n["declared_parents"] = plan[k]["parents"]
    for file in ("dispatches","models","decisions","generation","requests","cancelled","tools","commands",
                 "flow_summary","staged","steps"):
        require(part_file(path,file).is_file(), f"{arm}: missing {file}")
    summary, = rows(path,"flow_summary")
    count = int(summary["dispatches"])
    require(int(summary["nodes"])==len(nodes),"node count differs")
    tables = {f:index(rows(path,f),"dispatch_id") for f in ("dispatches","decisions","models","generation")}
    tables.update({f:index(rows(path,f),"id") for f in ("requests","cancelled")})
    overrides = check_outcomes(lambda name:tables[name].values(), count, True, cut)
    expected = []
    if arm.endswith(".changed"):
        i,p = cfg["target"]
        expected.append((i,cfg.get("attempt",0),p))
    require(overrides == expected,"wrong override or duplicate intervention")
    offers = defaultdict(list)
    for row in rows(path,"pool"):
        j = int(row["dispatch_id"])
        n = plan[labels[int(tables["dispatches"][j]["id"])]]
        require((int(row["tenant"]),int(row["model"])) == (n["tenant"],n["model"]), "wrong pool")
        offers[j].append((int(row["worker"]),int(row["unfinished"])))
    plugin = bool(cfg.get("online") and cfg["online"][0].startswith("so21:"))
    require(offers.keys()==(set(range(count)) if plugin else set()),"missing or unexpected worker views")

    attempts, last, sequence = {}, {}, []
    events = defaultdict(list)
    def event(at,*values):
        if at is not None:
            events[int(at)].append(values)
    for j in range(count):
        d,m,q,b = (tables[f][j] for f in ("dispatches","models","decisions","generation"))
        i,a = int(d["id"]),int(d["attempt"])
        k = labels[i]
        n,fact = plan[k],facts[k]
        arrival,finish = int(m["arrival_ns"]),int(m["finish_ns"])
        proposed,actual = int(d["proposed_p"]),int(d["actual_p"])
        offered = offers.get(j)
        if offered:
            domain = dict(offered)
            require(len(domain)==len(offered) and proposed in domain and actual in domain,"invalid P domain")
        require((int(q["send_ns"]),int(d["prompt"]),int(m["tenant"]),int(m["model"])) ==
                (arrival,n["prompt"],n["tenant"],n["model"]), f"{k}/{a}: dispatch shape or time")
        begin = fact["arrival_ns"] if not a else attempts[k,a-1]["finish_ns"]+n["retry"]["backoff_ns"]
        limit = n["retry"]["timeout_ns"]
        require(arrival==begin and arrival<=finish and a<=n["retry"]["max_retries"], f"{k}/{a}: arrival")
        if m["result"]!="cancelled":
            require((m["result"]=="model_timeout")== (limit>=0 and finish-arrival>limit),f"{k}/{a}: timeout")
        cancelled = j in tables["cancelled"]
        physical = tables["cancelled" if cancelled else "requests"][j]
        require(int(physical["p"])==actual,f"{k}/{a}: physical P mismatch")
        times,spans = intervals(physical,arrival,finish)
        stop = int(physical["requested_ns"]) if cancelled else None
        if cancelled:
            require(a==0 and [i,stop] in cfg.get("cancel",[]) and arrival<stop<=finish, "unbound cancellation")
        observed = ctx["obs"][k].get(a)
        generated = int(m["generated"])
        if ctx["meta"]["mode"]=="replay" and m["result"]=="success":
            require(generated==observed["output"],f"{k}/{a}: replay length differs")
        item = dict(key=k, attempt=a, dispatch_id=j, slot=i, arrival_ns=arrival, finish_ns=finish,
                    result=m["result"], generated=generated, proposed=proposed, actual=actual,
                    d=optional(physical["d"]), action=d["action"], requested_ns=stop, clock=times,
                    spans=spans, tools=[], retirements=[], pd_commands=[],
                    source_row=observed["row"] if observed else None,
                    missing_observations=([f for f in ("arrival_ns","prompt","finish_ns","output","status")
                                           if observed[f] is None] if observed else None),
                    work={field:int(b[field]) for field in ("verified","drafted","rejected","returned","capacity")})
        attempts[k,a] = item
        fact["attempts"].append(item)
        last[i] = m
        visible = dict(key=k, id=i, attempt=a, dispatch_id=j, send_ns=arrival, sample_ns=int(q["sample_ns"]),
                       tenant=n["tenant"],model=n["model"],prompt=n["prompt"],workers=offered)
        sequence.append(dict(view=visible,proposed=proposed,actual=actual))
        event(arrival,"dispatch",k,a,proposed,actual)
        event(stop,"cancel",k,a)
        for mark in ("admit","first","reserve","start","ready","decode"):
            event(times[mark],mark,k,a)
        event(finish,"model",k,a,m["result"],generated)
    for i,t in cfg.get("cancel",[]):
        target = attempts.get((labels[i],0))
        require(target and (target["requested_ns"]==t or target["finish_ns"]<t), "cancellation not accounted")
    for i,k in labels.items():
        fact = facts[k]
        require((i in last)==(fact["arrival_ns"] is not None),f"{k}: missing actual work")
        if i in last:
            m = last[i]
            if m["result"] in ("model_timeout","model_failure"):
                require(int(m["attempt"])==plan[k]["retry"]["max_retries"], f"{k}: dropped retry")
            if m["result"]!="success" or not plan[k]["tools"]:
                require((m["result"],int(m["finish_ns"])) == (fact["result"],fact["end_ns"]),f"{k}: bad end")
        event(fact["gate_ns"],"gate",k,tuple(fact["tied_at_close"]),fact["arrival_ns"] is not None)
        event(fact["end_ns"],"terminal",k,fact["result"])

    rules = [[n["id"],t["server"],t["duration_ns"],t["timeout_ns"],t["backoff_ns"]]
             for n in plan.values() for t in n["tools"]]
    bill = audit_tools(path,{"tool":rules},root/cfg["steps"],last,nodes,False)
    calls = {}
    for row in rows(path,"tools"):
        k,a,b = labels[int(row["id"])],int(row["attempt"]),int(row["tool_attempt"])
        tool = {f:int(v) for f,v in row.items() if f not in ("id","attempt")}
        require((k,a,b) not in calls,"duplicate tool attempt")
        calls[k,a,b] = tool
        attempts[k,a]["tools"].append(tool)
        event(tool["submit_ns"],"tool_submit",k,a,b,tool["server"])
        event(optional(row["start_ns"]),"tool_start",k,a,b)
        event(tool["end_ns"],"tool_end",k,a,b,tool["timeout"])
    require(int(summary["tools"])==len(calls),"tool count differs")
    service_overlaps(calls)
    for row in rows(path,"commands"):
        if row["kind"]!="pd":
            continue
        j = int(row["id"])
        require(0 <= j < count,"unknown physical PD owner")
        v = sequence[j]["view"]
        command = {f:int(row[f]) for f in ("serial","d","lane","pages","bytes","queued_ns","start_ns","end_ns")}
        attempts[v["key"],v["attempt"]]["pd_commands"].append(command)
        # Serialization IDs have meaning only within this arm.
        for marker,stamp in (("pd_start","start_ns"),("pd_end","end_ns")):
            event(command[stamp],marker,v["key"],v["attempt"],command["d"],command["lane"],command["bytes"])
    windows = defaultdict(list)
    staged = {}
    for file, fields in (("staged",("step","d","granted")),
                         ("steps",("step","d","granted","accepted","corrected","emitted","terminal","cancelled"))):
        for r in rows(path,file):
            j = int(r["dispatch_id"])
            require(0<=j<count, "step outside dispatch table")
            v = sequence[j]["view"]
            index_key = (j,int(r["step"]))
            if file=="staged":
                require(index_key not in staged, "duplicate staged grant")
                staged[index_key] = tuple(int(r[f]) for f in ("time_ns","d","granted"))
            else:
                require((int(r["id"]),int(r["attempt"])) == (v["id"],v["attempt"]),"wrong step owner")
                stamp = tuple(int(r[f]) for f in ("start_ns","d","granted"))
                require(staged.pop(index_key,None) == stamp, "retirement differs from staged grant")
                start,d,width = stamp
                end = int(r["time_ns"])
                owner = (v["key"],v["attempt"])
                windows[d,start,end].append((*owner,index_key[1],width))
                attempts[owner]["retirements"].append({f:int(r[f]) for f in ("start_ns","time_ns",*fields)})
            event(r["time_ns"],file,v["key"],v["attempt"],*(int(r[f]) for f in fields))
    require(not staged, "staged work without physical retirement")
    for key,item in attempts.items():
        retired = item["retirements"]
        require([r["step"] for r in retired] == list(range(len(retired))),
                f"missing or unordered retirement at {key}")
        require(sum(r["granted"] for r in retired)==item["work"]["verified"],
                f"grant ledger incomplete at {key}")
        if item["result"]=="success":
            require(1+sum(r["emitted"] for r in retired)==item["generated"],
                    f"delivered length differs from retirement ledger at {key}")
    simultaneous = [dict(d=d,start_ns=begin,end_ns=end,members=sorted(members))
                    for (d,begin,end),members in windows.items() if len(members)>1]
    gaps = occupancy(attempts)
    return dict(arm=arm, plugin=plugin, attempts=attempts, tools=calls, tool_bill=bill, nodes=facts,
                missing_windows=gaps, simultaneous=simultaneous,
                sequence=sequence, events={t:sorted(batch) for t,batch in events.items()},
                objectives=objectives(path,ctx["declaration"],facts)["ledger"],
                samples=samples(path,ctx,facts), drained_ns=int(summary["drained_ns"]))
