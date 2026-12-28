"""Read one C05 three-policy result. No engine calls, repricing or route search."""
from pathlib import Path
import json

import study
from research_api import receipt

CELLS = ("local","assigned","delayed")


def verify_launch(api,version,runs):
    """Match argv independently of the SDK's flag generator, before the first cell."""
    if tuple(runs)!=CELLS:
        raise ValueError("expected the original three policy cells in declaration order")
    plugin = version["artifacts"].get("bin/assigned.dll")
    if not plugin:
        raise ValueError("the assigned plugin needs a published v21-history build")
    options = {"local":["builtin","0","0"],"delayed":["builtin","0","1"],
               "assigned":[f"so21:inputs/{plugin}.dll","0","0"]}
    f = version["example"]["inputs"]
    for label,cfg in runs.items():
        expected = ["--pd20",f["templates"],f["cluster"],"4","1048576",f["topology"],"scan",
                    "--pd-flow",f["jobs"],f["rules"],"--feedback-pd","--pd-steps",f["steps"],
                    "--memory",f["memory"],"--windows",f["windows"],"--wire-routes",f["wire_routes"],
                    "--clock",f["clock"],"--draft-token-ns","1","--pd-pages","long",
                    "--online20",*options[label],"--cache","watch:1","1","0","0","copy",
                    "--step-stats","--share-links","--audit-owners"]
        if api.command(cfg)!=expected:
            raise ValueError(f"{label}: submitted arguments or frozen plugin differ from the C05 profile")


def verify_arm(path,label,cfg,summary):
    """Cross-check fixed SLOs against actual node and model evidence, including failures."""
    flow, = study.rows(path,"flow_summary")
    if flow["drained_ns"]!=summary["drained_ns"] or flow["dispatches"]!=summary["attempts"]:
        raise ValueError(f"{label}: flow and summary disagree")
    nodes = {}
    for r in study.rows(path,"nodes"):
        i = int(r["id"])
        if i in nodes:
            raise ValueError(f"{label}: duplicate node {i}")
        nodes[i] = r
    if nodes.keys()!=set(range(int(flow["nodes"]))):
        raise ValueError(f"{label}: incomplete node identities")
    last = {}
    for r in study.rows(path,"models"):
        i = int(r["id"])
        if i not in nodes:
            raise ValueError(f"{label}: model for unknown request {i}")
        if i not in last or int(r["attempt"])>int(last[i]["attempt"]):
            last[i] = r
    for i,n in nodes.items():
        if n["result"]!="skipped" and i not in last:
            raise ValueError(f"{label}: absent model attempt at {i}")
    for slot,row in enumerate(study.rows(path,"slo")):
        root,leaf = int(row["root"]),int(row["terminal"])
        start,end = int(nodes[root]["arrival_ns"]),int(nodes[leaf]["end_ns"])
        model = last.get(root)
        finish = int(model["finish_ns"]) if model and model["result"]=="success" else -1
        early = finish>=0 and finish-start<=int(row["model_limit_ns"])
        due = (nodes[root]["result"]==nodes[leaf]["result"]=="success" and
               end-start<=int(row["end_limit_ns"]))
        actual = tuple(int(row[k]) for k in
                       ("start_ns","model_finish_ns","end_ns","model_ok","end_ok","joint_ok"))
        if actual!=(start,finish,end,int(early),int(due),int(early and due)):
            raise ValueError(f"{label}: inconsistent fixed SLO at declaration {slot}")
        if model and row["tenant"]!=model["tenant"]:
            raise ValueError(f"{label}: SLO tenant differs from the model at declaration {slot}")
    if cfg.get("steps"):
        mode, = study.rows(path,"execution")
        if mode["requested"]!=cfg["execution"]:
            raise ValueError(f"{label}: execution request differs")


def review(results,cap=None):
    if cap is not None and (type(cap) is not int or cap<0):
        raise ValueError("cost_nano must be a nonnegative integer")
    root = results.directory
    version = study.read_json(study.ROOT/"C22.json")
    origin = receipt(results)
    plan = study.read_json(root/"study.json")
    verify_launch(study,version,plan["runs"])
    contract = version["example"]
    if plan["budget"]!=contract["budget"] or plan["rates"]!={k:contract["rates"] for k in CELLS}:
        raise ValueError("the policy budget requires the published workload and original tariff")
    decision = results.deploy("local")
    if decision.get("reason")=="incomplete_study":
        raise ValueError("resume the three policy cells before a budget decision")
    if decision["snapshot_sha256"]!=origin["snapshot_sha256"]:
        raise ValueError("snapshot changed before policy review")
    price = sum(contract["rates"].values())*2
    quoted = plan["budget"]["cost_nano"] if cap is None else cap
    candidates,within,pairs = {},{},{}
    base = root/"results"/"local"
    for label in CELLS:
        path = root/"results"/label
        arm = decision["arms"][label]
        if set(arm["excluded"])-{"over_budget","missed_objective"} or arm["forced"]:
            raise ValueError(f"{label}: not an independent comparable policy")
        requested, = study.rows(path,"execution")
        if requested["effective"]!="feedback":
            raise ValueError(f"{label}: unaccepted execution fallback {requested['reason']}")
        actual = [list(map(int,(r["root"],r["terminal"],r["model_limit_ns"],r["end_limit_ns"])))
                  for r in study.rows(path,"slo")]
        if actual!=contract["goals"]:
            raise ValueError(f"{label}: the ten original objective declarations are required")
        allocation = {r["stage"]+r["worker"]:int(r["ranks"]) for r in study.rows(path,"allocation")}
        if allocation!={key:2 for key in contract["rates"]} or (arm["cards"],arm["pages"])!=(32,454):
            raise ValueError(f"{label}: different device ranks or configured pages")
        cost = price*arm["drained_ns"]
        if cost!=arm["cost_nano"]:
            raise ValueError(f"{label}: unexpected rank charge")
        met = arm["joint_ok"]==len(actual)
        if met:
            candidates[label] = (cost,arm["drained_ns"])
        within[label] = dict(joint_ok=arm["joint_ok"],objectives=len(actual),cost_nano=cost,
                             slack_nano=quoted-cost,feasible=met and cost<=quoted)
        if label!="local":
            paired = list(study.paired(base,path))
            if any("absent" in (r["base"],r["case"]) for r in paired):
                raise ValueError(f"{label}: different logical populations")
            tally = {loss:sum(r["loss"]==loss for r in paired) for loss in ("late","lost")}
            if {k:v for k,v in tally.items() if v}!=decision["comparisons"][label]["losses"]:
                raise ValueError(f"{label}: per-request losses differ from the committed report")
            pairs[label] = dict(reference="local",requests=paired,losses=tally)
    best = min(candidates.values(),default=None)
    winners = [k for k,v in candidates.items() if v==best and within[k]["feasible"]]
    selected = winners[0] if len(winners)==1 else None
    why = None if selected else ("tie_on_cost_and_drain" if winners else
                                 "cost_limit" if best else "no_policy_meets_all_objectives")
    if cap is None and selected!=decision["selected"]:
        raise ValueError("deployment and independently recomputed budget differ")
    if origin!=receipt(results):
        raise ValueError("study changed during policy review")
    return dict(**origin,scope="committed_policy_outcomes",pairs=pairs,original_decision=decision,
                cost_nano=quoted,hypothetical_cap=cap is not None,rate_per_ns=price,
                minimum_qualifying_cost_nano=best[0] if best else None,policies=within,
                selected=selected,tied=winners if len(winners)>1 else [],reason=why,
                status="selected" if selected else "refused")


def register(sub):
    parser = sub.add_parser("policy-budget",help="pair local with assigned and delayed under one cost limit")
    parser.add_argument("source",type=Path)
    parser.add_argument("--cost-nano",type=int)
    parser.set_defaults(func=lambda a: print(json.dumps(
        study.Results(a.source).policy_budget(cost_nano=a.cost_nano),ensure_ascii=False,indent=2)))
