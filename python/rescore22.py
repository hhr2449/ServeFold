"""Reprice and recheck complete, verified transfer studies without dispatching again."""
import csv
from fractions import Fraction
from pathlib import Path

from windows20 import thresholds


def checks(rules, price):
    if not isinstance(rules, list) or not rules:
        raise ValueError("reviews requires a nonempty list of service limits")
    allowed = {"name","ttft_ms","e2e_ms","required_percent","gpu_hour_cost","max_cost"}
    result = []
    names = set()
    for rule in rules:
        if not isinstance(rule,dict) or rule.keys()-allowed:
            raise ValueError("unsupported transfer review; use TTFT, E2E, required_percent and optional GPU price or budget")
        band = {k:rule[k] for k in ("name","ttft_ms","e2e_ms","required_percent")}
        (x,y,p), = thresholds({"bands":[band]}).values()
        name = band["name"]
        if name in names:
            raise ValueError("duplicate review name "+name)
        names.add(name)
        rate = Fraction(str(rule.get("gpu_hour_cost",price)))
        cap = Fraction(str(rule["max_cost"])) if "max_cost" in rule else None
        if rate<=0 or (cap is not None and cap<0):
            raise ValueError("expected positive GPU-hour cost and nonnegative per-window max_cost")
        result.append(dict(name=name,ttft_ns=x,e2e_ns=y,required_percent=p,gpu_hour_cost=str(rate),
                           max_cost=None if cap is None else str(cap)))
    return result


def table(path):
    with path.open(newline="") as stream:
        yield from csv.DictReader(stream)


def passed(t,e,r):
    return t<=r["ttft_ns"] and e<=r["e2e_ns"]


def choose(rows):
    pool = [r for r in rows if r["eligible"]]
    if not pool:
        return dict(status="infeasible",selected=None,best=[])
    key = lambda r:(Fraction(r["cost"]),r["p90_e2e_ns"])
    minimum = min(map(key,pool))
    best = [r["candidate"] for r in pool if key(r)==minimum]
    return dict(status="winner" if len(best)==1 else "tie",
                selected=best[0] if len(best)==1 else None,best=best)


def recompute(root, result, rules, files):
    if result["status"]!="complete":
        raise ValueError("complete all windows before rechecking")
    reviews = [dict(rule=c,windows=[]) for c in checks(rules,result["price"])]
    def read(name):
        if name not in files or not (root/name).resolve().is_relative_to(root):
            raise ValueError("required evidence is not in the index: "+name)
        return table(root/name)
    for w in result["windows"]:
        name = w["window"]
        n = w["requests"]
        for item in reviews:
            item["windows"].append(dict(window=name,rows=[],impact=None))
        for cell in w["rows"]:
            m,policy = cell["candidate"].split("/")
            totals = [[0,0,0] for _ in reviews]
            size = 0
            for row in read(f"{name}/m{m}/cells/{policy}/requests.csv"):
                t = int(row["first"])-int(row["send"])
                e = int(row["finish"])-int(row["send"])
                size += 1
                for scores,item in zip(totals,reviews):
                    r = item["rule"]
                    x,y = t<=r["ttft_ns"],e<=r["e2e_ns"]
                    scores[0] += x
                    scores[1] += y
                    scores[2] += x and y
            if size!=n:
                raise ValueError("incomplete transfer request table")
            for (ttft,e2e,joint),item in zip(totals,reviews):
                r = item["rule"]
                cost = Fraction(r["gpu_hour_cost"])*cell["gpu_ns"]/3600000000000
                allowed = r["max_cost"] is None or cost<=Fraction(r["max_cost"])
                need = (r["required_percent"]*n+99)//100
                item["windows"][-1]["rows"].append(dict(candidate=cell["candidate"],ttft_good=ttft,
                    e2e_good=e2e,joint=joint,needed=need,separate=min(ttft,e2e)>=need,
                    within_budget=allowed,eligible=allowed and joint>=need,cost=str(cost),
                    p90_e2e_ns=cell["p90_e2e_ns"]))
        if w["impact"] and w["impact"]["status"]=="complete":
            suffix = "/control/alternate-diff/impact.csv"
            paths = [p for p in files if p.startswith(name+"/m") and p.endswith(suffix)]
            if len(paths)!=1:
                raise ValueError("expected exactly one verified intervention per window")
            for item in reviews:
                item["windows"][-1]["impact"] = dict(lost=[],recovered=[],before=0,after=0)
            size = 0
            for row in read(paths[0]):
                if row["presence"]!="paired":
                    raise ValueError("transfer requires identical request populations")
                size += 1
                a,b,c,d = [int(row[k]) for k in ("before_ttft_ns","before_e2e_ns","after_ttft_ns","after_e2e_ns")]
                for item in reviews:
                    x = item["windows"][-1]["impact"]
                    old,new = passed(a,b,item["rule"]),passed(c,d,item["rule"])
                    x["before"] += old
                    x["after"] += new
                    if old!=new:
                        x["recovered" if new else "lost"].append(int(row["id"]))
            if size!=n:
                raise ValueError("incomplete intervention population")
    for item in reviews:
        windows = item["windows"]
        common = {}
        for i,w in enumerate(windows):
            w["choice"] = choose(w["rows"])
            for row in w["rows"]:
                key = row["candidate"]
                s = common.setdefault(key,dict(candidate=key,eligible=True,cost="0",p90_e2e_ns=0))
                s["eligible"] &= row["eligible"]
                s["cost"] = str(Fraction(s["cost"])+Fraction(row["cost"]))
                s["p90_e2e_ns"] = max(s["p90_e2e_ns"],row["p90_e2e_ns"])
            locked = result["development"]["cost"]["selected"]
            selected = next((r for r in w["rows"] if r["candidate"]==locked),None)
            w["original_choice"] = locked
            w["original_eligible"] = selected["eligible"] if selected is not None else None
        item["all_windows"] = choose(list(common.values()))
    return reviews


def rescore(run,rules):
    """Re-evaluate monetary budgets and personal service limits for a transfer study."""
    from report22 import verify
    root = Path(run).resolve()
    index = verify(root)
    if index["kind"]!="transfer":
        raise ValueError("rescore needs a transfer study")
    return dict(id=index["id"],reviews=recompute(root,index["result"],rules,index["artifacts"]))
