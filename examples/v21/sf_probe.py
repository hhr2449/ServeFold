"""Choose a single isolated measurement by worst remaining decision loss."""
from fractions import Fraction

from sf_calibration import elapsed, integer, probe_interval


def _choice(rows, names, goal):
    # rows contains only feasible route costs. Certifying no solution is
    # a valid action only if no world in this observation admits a route.
    possibilities = [rows[n] for n in names]
    if not any(possibilities):
        return (0,0,0), dict(action="no_solution")
    common = set.intersection(*(set(r) for r in possibilities))
    if not common:
        classes = len({frozenset(r) for r in possibilities})
        return (1,classes,0), dict(action="ambiguous", feasible_sets=classes)
    if goal == "feasible":
        return (0,0,0), dict(action="choose", routes=sorted(common))
    regret = {d:max(r[d]-min(r.values()) for r in possibilities) for d in common}
    best = min(regret.values())
    return (0,0,best), dict(action="choose", routes=sorted(d for d in common if regret[d]==best),
                            minimax_regret=best)


def _evaluate(spec, rows, probe, goal):
    link = str(integer(probe["link"]))
    if link not in spec["links"]:
        raise ValueError("probe link is outside this calibration")
    size = integer(probe["bytes"],1)
    intervals = {}
    for n in rows:
        t = elapsed(spec["page_bytes"],size,spec["worlds"][n]["prices"][link])
        intervals[n] = probe_interval(t,probe)

    # Every attainable interior set is contained in the set at a left
    # endpoint. Loss cannot improve by adding worlds. Keep equality on
    # both sides, including an isolated ambiguity at a touching endpoint.
    worst = None
    witness = None
    for y in sorted({lo for lo,_ in intervals.values()}):
        names = [n for n,(lo,hi) in intervals.items() if lo <= y <= hi]
        score, choice = _choice(rows,names,goal)
        if worst is None or score > worst:
            worst = score
            witness = dict(reading_ns=str(y), worlds=names, **choice)

    # Tie-break equally decisive probes by remaining absolute separation
    # between worlds which lack a common optimal action. Ties are allowed.
    margin = None
    names = list(rows)
    for i,n in enumerate(names):
        for m in names[:i]:
            if _choice(rows,[n,m],goal)[0] == (0,0,0):
                continue
            a,b = intervals[n]
            c,d = intervals[m]
            gap = max(a-d,c-b)
            margin = gap if margin is None else min(margin,gap)
    gap = margin if margin is not None else Fraction(0)
    key = (worst, -gap, size, int(link))
    detail = dict(probe=probe, worst_score=list(worst), witness=witness,
                  separation_ns=None if margin is None else str(margin),
                  predicted_ns={k:[str(a),str(b)] for k,(a,b) in intervals.items()})
    return key, detail


def plan(spec, table):
    """A hard deployment conflict outranks all finite monetary regret."""
    goal = spec.get("goal","min_cost")
    if goal not in ("min_cost","feasible"):
        raise ValueError("goal must be min_cost or feasible")
    if any(c["state"] == "needs_evidence" for row in table.values() for c in row.values()):
        return dict(next_probe=None,reason="missing_cell_evidence")
    rows = {n:{d:c["cost_nano"] for d,c in r.items() if c["state"] == "certain_feasible"}
            for n,r in table.items()}
    initial, choice = _choice(rows,list(rows),goal)
    report = dict(goal=goal, initial_score=list(initial), before=choice,
                  next_probe=None, probes=[])
    if initial == (0,0,0):
        return dict(report,reason="decision_already_resolved")
    ranked = sorted((_evaluate(spec,rows,p,goal) for p in spec.get("probes",[])),
                    key=lambda entry:entry[0])
    report["probes"] = [detail for _,detail in ranked]
    if not ranked:
        return dict(report,reason="no_probe_shapes")
    key, detail = ranked[0]
    if key[0] >= initial:
        return dict(report,reason="no_guaranteed_improvement")
    return dict(report,next_probe=detail["probe"],worst_after=detail["worst_score"])


def observation(probe, reading_ns, *, kind, source):
    """Invert |reading-t| <= abs_ns + relative*t for integer service time."""
    y = Fraction(str(reading_ns))
    a = Fraction(str(probe.get("abs_ns",0)))
    r = Fraction(str(probe.get("relative",0)))
    if min(y,a,r)<0 or r>=1:
        raise ValueError("need nonnegative reading and noise, relative < 1")
    lower = (y-a)/(1+r)
    upper = (y+a)/(1-r)
    lo = max(0,-(-lower.numerator//lower.denominator))
    hi = upper.numerator//upper.denominator
    if lo > hi:
        raise ValueError("reading and error bound admit no integer duration")
    return dict(link=probe["link"], bytes=probe["bytes"], lo_ns=lo, hi_ns=hi,
                scope="isolated",kind=kind,source=source)
