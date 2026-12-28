"""Finite calibration decisions over committed cells. Never rescale a trace."""
from itertools import product
from math import prod

from sf_calibration import accepts, candidates, domain, integer


YES = "certain_feasible"
NO = "certain_infeasible"
ASK = "needs_evidence"


def limiting_objective(rows):
    """Smallest observed slack. Never shift other events to estimate a replay."""
    worst = None
    occurrences = {}
    for r in rows:
        key = (r["root"],r["terminal"],r["model_limit_ns"],r["end_limit_ns"])
        occurrence = occurrences.get(key,0)
        occurrences[key] = occurrence+1
        identity = dict(root=key[0],terminal=key[1],model_limit_ns=key[2],
                        end_limit_ns=key[3],occurrence=occurrence)
        for clock,end,limit in (("model","model_finish_ns","model_limit_ns"),
                                ("end","end_ns","end_limit_ns")):
            if r[end] in (None,"","-1",-1):
                return dict(identity,clock=clock,slack_ns=None,reason="missing_terminal")
            deadline = integer(r["start_ns"])+integer(r[limit])
            actual = integer(r[end])
            slack = deadline-actual
            if worst is None or slack < worst["slack_ns"]:
                worst = dict(identity,clock=clock,slack_ns=slack,
                             actual_ns=actual,deadline_ns=deadline)
    return worst


def _unique(values, key):
    if not values or len(set(values)) != len(values):
        raise ValueError(f"empty or duplicate {key}")
    return list(values)


def _enumerate(spec, domains):
    links = list(domains)
    known = {}
    rejected = {}
    for name, world in spec["worlds"].items():
        prices = world["prices"]
        if not name or set(prices) != set(links):
            raise ValueError(f"missing or extraneous price in {name!r}")
        incompatible = [k for k in links if not accepts(domains[k], prices[k])]
        if incompatible:
            rejected[name] = incompatible
            continue
        key = tuple(tuple(prices[k]) for k in links)
        if key in known:
            raise ValueError("duplicate price vector in a fixed study")
        known[key] = name
    if spec["mode"] == "listed":
        return list(known.values()), rejected, None
    if spec["mode"] != "independent":
        raise ValueError("mode must be listed or independent")
    if any(d["count"] is None for d in domains.values()):
        return [], rejected, "unbounded_or_unexpanded"
    total = prod(d["count"] for d in domains.values())
    if total > integer(spec.get("max_worlds", 4096), 1):
        return [], rejected, "world_limit"
    names = []
    for key in product(*(candidates(domains[k]) for k in links)):
        if key in known:
            names.append(known[key])
        else:
            name = "unpriced:" + ",".join(f"{k}={s}+{b}" for k,(s,b) in zip(links,key))
            if name in spec["worlds"]:
                raise ValueError("reserved scenario name")
            names.append(name)
    return names, rejected, None


def _cell(spec, name, route, cell, seen, setup):
    def unknown(reason):
        return dict(state=ASK, reason=reason, run=cell.get("run"))

    if not cell:
        return unknown("missing_cell")
    if cell.get("committed") is not True:
        return unknown("uncommitted")
    if cell.get("intervention") not in (0, "0"):
        return unknown("forced_or_unmarked")
    if (cell["study_id"],cell["world"],cell["route"]) != (spec["study_id"],name,route):
        raise ValueError("cell has a different study, calibration or route")
    run,arm = cell["run"],cell["arm"]
    if not run or arm not in ("single","base","changed"):
        raise ValueError("invalid committed arm identity")
    if run in seen:
        raise ValueError(f"reused physical run {run}")
    seen.add(run)
    if integer(cell["objectives"]) != spec["objectives"]:
        return unknown("objective_denominator_changed")
    if cell.get("joint_ok") in (None,""):
        return unknown("missing_joint_count")
    ok = integer(cell["joint_ok"])
    if ok > spec["objectives"]:
        raise ValueError("joint_ok exceeds the fixed denominator")
    pages, cards = integer(cell["pages"]),integer(cell["cards"])
    cap = spec["budget"]
    fails = []
    if ok < spec["objectives"]:
        fails.append("joint_deadline")
    if cards > cap["cards"]:
        fails.append("cards")
    if pages > cap["pages"]:
        fails.append("pages")
    evidence = dict(run=run,arm=arm,joint_ok=ok,cards=cards,pages=pages,
                    unreferenced_links=cell.get("unreferenced_links",[]))
    if "archived_run" in cell:
        evidence["archived_run"] = cell["archived_run"]
    if "limiting_objective" in cell:
        evidence["limiting_objective"] = cell["limiting_objective"]
    if not cell.get("groups") or cell.get("cost_nano") in (None,""):
        return dict(evidence,state=NO if fails else ASK,reasons=fails,
                    reason="missing_tariff",eligible=False)
    # One entry per physical worker. A colocated P/D pair is one group.
    groups = {w:(integer(ranks,1),integer(rate)) for w,(ranks,rate) in cell["groups"].items()}
    if sum(n for n,_ in groups.values()) != cards:
        raise ValueError(f"physical card count mismatch at {run}")
    drain = integer(cell["drained_ns"])
    price = sum(n*rate for n,rate in groups.values())
    cost = drain * price
    if (cards*drain,cost) != (integer(cell["card_ns"]),integer(cell["cost_nano"])):
        raise ValueError(f"allocation or charge mismatch at {run}")
    if setup.setdefault(route,(groups,pages)) != (groups,pages):
        raise ValueError(f"resources or rates changed for {route}")
    eligible = not fails
    if cost > cap["cost_nano"]:
        fails.append("cost_nano")
    return dict(evidence,state=NO if fails else YES,reasons=fails,eligible=eligible,
                cost_nano=cost,card_ns=cards*drain,drained_ns=drain,
                cost_slack_nano=cap["cost_nano"]-cost,price_per_ns=price)


def _worst(pairs):
    value, name = max(pairs)
    return dict(value=value, world=name)


def _summary(route, table, oracle, budget):
    known = {w:r[route] for w,r in table.items() if r[route]["state"] != ASK}
    by_state = {k:[w for w,r in table.items() if r[route]["state"] == k] for k in (YES,NO,ASK)}
    complete = len(known) == len(table)
    state = YES if len(by_state[YES]) == len(table) else (
        NO if len(by_state[NO]) == len(table) else ASK)
    out = dict(state=state, witnesses=by_state, required_budget=None,
               worst_cost=None, worst_overrun=None, worst_regret=None)
    if not complete or any("cost_nano" not in c for c in known.values()):
        out["reason"] = "missing_cell_evidence"
        return out
    worst = _worst((c["cost_nano"],w) for w,c in known.items())
    out["worst_cost"] = worst
    out["worst_overrun"] = dict(value=max(0,worst["value"]-budget),world=worst["world"])
    if any(not c["eligible"] for c in known.values()):
        out["reason"] = "non_price_failure"
    else:
        out["required_budget"] = worst["value"]
        if all(oracle[w] is not None for w in known):
            out["worst_regret"] = _worst((c["cost_nano"]-oracle[w],w) for w,c in known.items())
    return out


def decide(spec, observations=()):
    """Use relative cost_nano, ns, bytes and fixed external objective counts."""
    links = _unique(spec["links"], "links")
    routes = _unique(spec["routes"], "routes")
    if not spec["study_id"] or any(str(integer(k)) != k for k in links):
        raise ValueError("need a study identity and decimal link strings")
    if type(spec["objectives"]) is not int or spec["objectives"] < 1:
        raise ValueError("objectives must be a fixed positive integer")
    normalized = {}
    for name,world in spec["worlds"].items():
        prices = {k:[integer(s),integer(b,1)] for k,(s,b) in world["prices"].items()}
        normalized[name] = dict(world,prices=prices)
    spec = dict(spec,worlds=normalized)
    cap = spec["budget"]
    for k in ("cards","pages","cost_nano"):
        if type(cap[k]) is not int or cap[k] < 0:
            raise ValueError(f"bad limit: {k}")
    grouped = {k:[] for k in links}
    for row in observations:
        key = str(integer(row["link"]))
        if key not in grouped:
            raise ValueError(f"unknown measured link {key}")
        grouped[key].append(row)
    domains = {k:domain(spec["page_bytes"],rows) for k,rows in grouped.items()}
    output = dict(study_id=spec["study_id"], mode=spec["mode"], domains=domains, budget=cap,
                  objectives=spec["objectives"], least_common_budget=None, common_routes=[])
    if "quote" in spec:
        output["hypothetical_tariff"] = spec["quote"]
    if any(d["state"] == "conflict" for d in domains.values()):
        return dict(output, state="conflict", reason="no_integer_price")
    names, rejected, issue = _enumerate(spec, domains)
    output["excluded_worlds"] = rejected
    if issue:
        return dict(output, state=ASK, reason=issue)
    if not names:
        if not spec["worlds"]:
            return dict(output, state=ASK, reason="missing_hypotheses")
        return dict(output, state="conflict", reason="no_compatible_listed_world")
    seen, setup, table, oracle = set(), {}, {}, {}
    for name in names:
        cells = spec["worlds"].get(name,{}).get("cells",{})
        if set(cells)-set(routes):
            raise ValueError(f"unexpected route for {name}")
        row = {r:_cell(spec,name,r,cells.get(r,{}),seen,setup) for r in routes}
        table[name] = row
        eligible = [c["cost_nano"] for c in row.values() if c.get("eligible")]
        oracle[name] = None if any(c["state"] == ASK for c in row.values()) else min(eligible,default=None)
    summaries = {r:_summary(r,table,oracle,cap["cost_nano"]) for r in routes}
    common = [r for r,d in summaries.items() if d["state"] == YES]
    complete = {name:row for name,row in table.items() if all(c["state"]!=ASK for c in row.values())}
    missing = len(complete) != len(table)
    required = [d["required_budget"] for d in summaries.values() if d["required_budget"] is not None]
    upper = min(required, default=None)
    all_fail = all(d["state"] == NO for d in summaries.values())
    output.update(cells=table, routes=summaries, common_routes=common,
                  prices={n:spec["worlds"][n]["prices"] for n in names if n in spec["worlds"]},
                  state=YES if common else NO if all_fail else ASK,
                  certified_budget=upper, oracle_cost=oracle)
    output["coverage"] = dict(complete_worlds=len(complete),possible_worlds=len(table))
    from sf_probe import plan
    if missing:
        output.update(reason="missing_cell_evidence", next_probe=None)
        if complete:
            output["conditional_only"] = dict(worlds=list(complete),measurement=plan(spec,complete))
    else:
        output["least_common_budget"] = upper
        if upper is None:
            output["reason"] = "no_route_meets_all_non_price_limits"
        elif not common:
            output["reason"] = "insufficient_budget" if all_fail else "depends_on_calibration"
        output["measurement"] = plan(spec,table)
        output["next_probe"] = output["measurement"]["next_probe"]
    return output
