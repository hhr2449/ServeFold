"""Pre-dispatch policy certificates over declared integer intervals. No log or result I/O."""
from dataclasses import asdict, is_dataclass
from itertools import combinations
from math import prod


def _int(x):
    if type(x) is not int:
        raise ValueError("expected an integer")
    return x


def _natural(x):
    if _int(x)<0:
        raise ValueError("expected a nonnegative integer")
    return x


def visible(view, tail_before_ns, *, period_ns, delay_ns):
    """G05 proposal after report consumption, before assigned()."""
    if is_dataclass(view):
        view = asdict(view)
    keys = {"dispatch_id","id","attempt","send_ns","sample_ns","prompt",
            "tenant","model","offered"}
    if set(view)!=keys:
        raise ValueError("supply the pre-proposal View only")
    send = _natural(view["send_ns"])
    watermark = max(0,send-_natural(delay_ns))
    if _natural(period_ns):
        watermark -= watermark%period_ns
    if _natural(view["sample_ns"])!=watermark or _natural(view["prompt"])==0:
        raise ValueError("invalid sample or prompt")
    stale = watermark<send
    counts,rank = {},[]
    for p,n in view["offered"]:
        if _natural(p)>=len(tail_before_ns) or p in counts:
            raise ValueError("invalid offered worker")
        counts[p] = _natural(n)
        tail = _natural(tail_before_ns[p])
        residual = max(0,tail-send) if stale and n else 0
        rank.append((n,residual,p))
    if not rank:
        raise ValueError("empty offered pool")
    least = min(counts,key=lambda p:(counts[p],p))
    proposed = min(rank)[2]
    # A currently reported assignment may already have unlocked. This is
    # a domain, not a read of the live queue. No release if sample==send.
    hidden = {f"unreported:{p}":[0,n if stale else 0] for p,n in counts.items()}
    cut = dict(view,offered=[list(pair) for pair in view["offered"]],
               tail_before_ns=list(tail_before_ns),period_ns=period_ns,delay_ns=delay_ns)
    return dict(cut=cut,dispatch_id=view["dispatch_id"],send_ns=send,sample_ns=watermark,
                age_ns=send-watermark,rank=sorted(rank),least=least,residual=proposed,
                hidden_counts=hidden)


def _expr(raw, domain):
    if type(raw) is int:
        return _natural(raw),{}
    base,weights = raw
    if weights.keys()-domain.keys():
        raise ValueError("unknown uncertainty axis")
    return _int(base),{k:_int(v) for k,v in weights.items() if v}


def _minus(left,right):
    terms = dict(left[1])
    for k,c in right[1].items():
        terms[k] = terms.get(k,0)-c
    return left[0]-right[0],{k:c for k,c in terms.items() if c}


def _bounds(expr,box):
    lo = hi = expr[0]
    for k,c in expr[1].items():
        a,b = box[k]
        lo += c*(a if c>0 else b)
        hi += c*(b if c>0 else a)
    return lo,hi


def _intersects(a,b):
    return all(a[k][0]<=hi and lo<=a[k][1] for k,(lo,hi) in b.items())


def _volume(box):
    return prod(hi-lo+1 for lo,hi in box.values())


def _profiles(arms,box,objectives,rate,budget):
    profiles = {}
    for label,arm in arms.items():
        if set(arm)!={"drain_ns","slo_ns"} or len(arm["slo_ns"])!=len(objectives):
            raise ValueError("need one forecast per fixed objective in declaration order")
        drain = _expr(arm["drain_ns"],box)
        checks = []
        if rate:
            checks.append((drain,budget["cost_nano"]//rate))
        for pair,goal in zip(arm["slo_ns"],objectives):
            model,end = pair
            checks.extend(((_expr(model,box),goal[3]),(_expr(end,box),goal[4])))
        if _bounds(drain,box)[0]<0 or any(_bounds(t,box)[0]<0 for t,_ in checks):
            raise ValueError("negative forecast duration")
        profiles[label] = drain,checks
    return profiles


def _split_axis(expr,box):
    return max(expr[1], key=lambda k:abs(expr[1][k])*(box[k][1]-box[k][0]))


def _classify(box,profiles):
    """Constant eligibility and winner set, or a dimension to refine."""
    eligible = {}
    for label,(duration,checks) in profiles.items():
        split = None
        for expr,cap in checks:
            low,high = _bounds(expr,box)
            if low>cap:
                break
            if high>cap:
                split = expr
        else:
            if split is not None:
                return _split_axis(split,box)
            eligible[label] = duration
    best = []
    if eligible:
        # All candidates have exactly the same nonnegative price per ns.
        # Even if the price is zero, C's secondary key is drain time.
        ref = min(eligible,key=lambda k:_bounds(eligible[k],box)[0])
        for label,duration in eligible.items():
            gap = _minus(duration,eligible[ref])
            lo,hi = _bounds(gap,box)
            if lo==hi==0:
                best.append(label)
            elif lo<=0:
                return _split_axis(gap,box)
    return dict(eligible=sorted(eligible),best=sorted(best),
                selected=best[0] if len(best)==1 else None)


def _certify(regions,limit):
    queue = list(regions)
    cells = []
    while queue:
        box,profiles = queue.pop()
        result = _classify(box,profiles)
        if isinstance(result,str):
            if len(queue)+len(cells)+2>limit:
                return None
            a,b = box[result]
            mid = (a+b)//2
            for pair in ((a,mid),(mid+1,b)):
                queue.append(({**box,result:pair},profiles))
        else:
            cells.append(dict(result,box=box))
    return cells


def _margin(regions,labels,rate):
    """Baseline with independent envelopes, dropping shared error cancellation."""
    summary = {}
    for label in labels:
        ranges,always,possible = [],True,False
        for box,profiles in regions:
            drain,checks = profiles[label]
            ranges.append(_bounds(drain,box))
            always &= all(_bounds(expr,box)[1]<=cap for expr,cap in checks)
            possible |= all(_bounds(expr,box)[0]<=cap for expr,cap in checks)
        a,b = min(r[0] for r in ranges),max(r[1] for r in ranges)
        summary[label] = dict(drain_ns=[a,b],cost_nano=[a*rate,b*rate],
                              always_pass=always,may_pass=possible)
    winner = next((k for k,r in summary.items() if r["always_pass"] and
                   all(j==k or not t["may_pass"] or r["drain_ns"][1]<t["drain_ns"][0]
                       for j,t in summary.items())),None)
    return dict(selected=winner,arms=summary)


def _dominant(regions,summary):
    # A loser's changing eligibility need not prevent a choice, even if
    # its slanted SLO boundary is expensive to partition exactly.
    for label,info in summary.items():
        if not info["always_pass"]:
            continue
        if all(_bounds(_minus(arms[label][0],drain),box)[1]<0
               for box,arms in regions for other,(drain,checks) in arms.items()
               if other!=label and all(_bounds(t,box)[0]<=cap for t,cap in checks)):
            return label
    return None


def _closest(left,right):
    x,y = {},{}
    for k,(a,b) in left.items():
        c,d = right[k]
        if b<c:
            x[k],y[k] = b,c
        elif d<a:
            x[k],y[k] = a,d
        else:
            x[k] = y[k] = max(a,c)
    return x,y


def _queries(domain,spec,send):
    allowed,excluded = {},{}
    for name,item in spec.items():
        if set(item)!={"kind","axis","ready_ns","error"}:
            raise ValueError("specify an axis, query type, readiness and absolute error")
        k = item["axis"]
        if k not in domain:
            raise ValueError("query outside the uncertainty domain")
        count = k.startswith("unreported:")
        ready = _natural(item["ready_ns"])
        if item["kind"]!=("unlock_count" if count else "prior_meter"):
            excluded[name] = "not_a_predecision_measurement"
        elif ready>send or (count and ready!=send):
            excluded[name] = "wrong_cut_or_too_late"
        else:
            allowed[name] = k,_natural(item["error"])
    return allowed,excluded


def _cover(edges,limit):
    names = sorted(set().union(*edges))
    work = 0
    for n in range(1,len(names)+1):
        for fields in combinations(names,n):
            work += 1
            if work>limit:
                return None
            if all(not edge.isdisjoint(fields) for edge in edges):
                return list(fields)


def _observations(cells,allowed,excluded,limit):
    """Minimum fixed set of pre-action scalar queries, not an adaptive tree."""
    result = dict(minimum=None,fields=None,excluded=excluded,
                  all_outcomes_selectable=all(c["selected"] is not None for c in cells))
    edges,missing = set(),set()
    for a,b in combinations(cells,2):
        if a["selected"]==b["selected"]:
            continue
        # The cells are rectangles, so the nearest coordinates can all
        # be attained simultaneously, even for two meters of one axis.
        x,y = _closest(a["box"],b["box"])
        distinct = frozenset(n for n,(k,e) in allowed.items() if abs(x[k]-y[k])>2*e)
        if not distinct:
            if not missing:
                result["witness"] = [dict(at=x,selected=a["selected"]),
                                     dict(at=y,selected=b["selected"])]
            missing.add(frozenset(k for k in x if x[k]!=y[k]))
        else:
            edges.add(distinct)
    if missing:
        # Information lower requirement assuming all usable queries plus
        # exact coordinates. These axes are not authorized measurements.
        axes = _cover(missing,limit)
        return dict(result,state="not_separable",missing_exact_axes=axes,
                    gap_search_complete=axes is not None)
    if not edges:
        return dict(result,state="constant_action",minimum=0,fields=[])
    fields = _cover(edges,limit)
    if fields is None:
        return dict(result,state="search_incomplete")
    return dict(result,state="minimum",minimum=len(fields),fields=fields)


def assess(view, tail_before_ns, plan, *, period_ns, delay_ns, readings=None, max_boxes=256):
    """Conditional forecast. Only declared pre-cut facts and envelopes enter."""
    proposal = visible(view,tail_before_ns,period_ns=period_ns,delay_ns=delay_ns)
    send = proposal["send_ns"]
    result = dict(scope="predecision",status="refused",selected=None,proposal=proposal,
                  affected=None,point=None,simple=None,observations=None)

    def refuse(reason,**more):
        return dict(result,reason=reason,**more)

    required = {"source","as_of_ns","cut","policies","groups","budget","objectives",
                "factors","branches"}
    if required-plan.keys():
        return refuse("missing_evidence",missing=sorted(required-plan.keys()))
    if plan.keys()-required-{"observations"}:
        raise ValueError("only predeclared plan fields are allowed")
    if not plan["source"] or _natural(plan["as_of_ns"])>send:
        return refuse("unbound_or_late_forecast")
    if plan["cut"]!=proposal["cut"]:
        return refuse("different_decision_cut")
    result.update(source=plan["source"],as_of_ns=plan["as_of_ns"])
    labels,goals = plan["policies"],plan["objectives"]
    if len(labels)<2 or not all(labels.values()) or len(set(labels.values()))!=len(labels):
        return refuse("need_distinct_unforced_policies")
    if not goals:
        return refuse("no_objectives")
    for root,terminal,tenant,model_cap,end_cap in goals:
        _natural(model_cap)
        _natural(end_cap)
    groups,budget = plan["groups"],plan["budget"]
    if not groups or set(budget)!={"cards","pages","cost_nano"}:
        return refuse("need_cards_pages_cost_nano_and_rates")
    cards = pages = rate = 0
    for ranks,capacity,price in groups.values():
        if _natural(ranks)==0:
            raise ValueError("empty worker group")
        cards += ranks
        pages += _natural(capacity)
        rate += ranks*_natural(price)
    result.update(cards=cards,pages=pages,rate_per_ns=rate,objectives=len(goals))
    _natural(budget["cost_nano"])
    if cards>_natural(budget["cards"]) or pages>_natural(budget["pages"]):
        return refuse("no_qualified_arm",over_budget=True)

    domain = {k:tuple(v) for k,v in proposal["hidden_counts"].items()}
    nominal = {k:(0,0) for k in domain}
    for k,(a,m,b) in plan["factors"].items():
        if not k or k.startswith("unreported:") or not _int(a)<=_int(m)<=_int(b):
            raise ValueError("invalid forecast axis")
        domain[k] = a,b
        nominal[k] = m,m
    if len(plan["branches"])>_natural(max_boxes):
        return refuse("partition_limit")
    regions = []
    for i,branch in enumerate(plan["branches"]):
        if set(branch)!={"when","arms"}:
            raise ValueError("need a control guard and all candidate forecasts")
        box = domain.copy()
        for k,(lo,hi) in branch["when"].items():
            if k not in domain or not domain[k][0]<=_int(lo)<=_int(hi)<=domain[k][1]:
                raise ValueError("guard outside declared domain")
            box[k] = lo,hi
        if any(_intersects(box,prior) for prior,_ in regions):
            return refuse("overlapping_control_branches",branch=i)
        arms = branch["arms"]
        if arms.keys()!=labels.keys():
            return refuse("missing_evidence",branch=i,
                          missing=sorted(labels.keys()-arms.keys()),
                          unexpected=sorted(arms.keys()-labels.keys()))
        for label,row in arms.items():
            if row is None or any(row.get(k) is None for k in ("drain_ns","slo_ns")):
                return refuse("missing_evidence",branch=i,candidate=label)
            if len(row["slo_ns"])!=len(goals) or any(
                    pair is None or len(pair)!=2 or None in pair for pair in row["slo_ns"]):
                return refuse("objective_identity_or_multiplicity",branch=i,candidate=label)
        profiles = _profiles(arms,box,goals,rate,budget)
        regions.append((box,profiles))
    uncovered = _volume(domain)-sum(_volume(b) for b,_ in regions)
    if uncovered:
        return refuse("uncovered_control_branch",uncovered_points=uncovered)
    allowed,excluded = _queries(domain,plan.get("observations",{}),send)
    if readings:
        narrowed = domain.copy()
        for name,y in readings.items():
            if name not in allowed:
                return refuse("unavailable_observation",field=name)
            k,e = allowed.pop(name)
            a,b = narrowed[k]
            lo,hi = max(a,_int(y)-e),min(b,y+e)
            if lo>hi:
                return refuse("conflicting_evidence",field=name)
            narrowed[k] = lo,hi
        result["readings"] = dict(readings)
        regions = [({k:(max(a,narrowed[k][0]),min(b,narrowed[k][1]))
                     for k,(a,b) in box.items()},profiles)
                   for box,profiles in regions if _intersects(box,narrowed)]
        # Do not evaluate a nominal point lying outside the narrowed domain.
        for k,(a,b) in narrowed.items():
            v = max(a,min(nominal[k][0],b))
            nominal[k] = v,v
    ref = next(p for b,p in regions if _intersects(nominal,b))
    result.update(point=_classify(nominal,ref),simple=_margin(regions,labels,rate))
    cells = _certify(regions,max_boxes)
    if cells is None:
        summary = result["simple"]["arms"]
        winner = _dominant(regions,summary)
        if winner is not None:
            maybe = sorted(k for k,r in summary.items() if r["may_pass"] and not r["always_pass"])
            return dict(result,status="selected",selected=winner,reason="strict_dominance",
                        possible_best=[winner],possibly_affected=maybe,
                        observations=dict(state="constant_action",minimum=0,fields=[],
                                          excluded=excluded,all_outcomes_selectable=True))
        return refuse("partition_limit")
    actions = {c["selected"] for c in cells}
    affected = [label for label in labels if len({
        (label in c["eligible"],label in c["best"],label==c["selected"]) for c in cells})>1]
    result.update(cells=cells,affected=sorted(affected),
                  possible_best=sorted({k for c in cells for k in c["best"]}),
                  observations=_observations(cells,allowed,excluded,max_boxes**2))
    if len(actions)==1 and None not in actions:
        return dict(result,status="selected",selected=cells[0]["selected"],reason="invariant")
    if all(not c["eligible"] for c in cells):
        return refuse("no_qualified_arm")
    if all(len(c["best"])>1 for c in cells):
        return refuse("tie_on_cost_and_drain")
    return refuse("decision_depends_on_uncertainty")


def from_plan(path, view, tail_before_ns, *, period_ns, delay_ns, readings=None, max_boxes=256):
    """Read a forecast only. The current cut must come from the caller."""
    import json
    from pathlib import Path
    plan = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    return assess(view,tail_before_ns,plan,period_ns=period_ns,delay_ns=delay_ns,
                  readings=readings,max_boxes=max_boxes)
