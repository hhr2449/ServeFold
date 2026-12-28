"""Study unforced policies and one intervention, then verify by independent full replay."""
import csv
import json
from pathlib import Path
import subprocess
import sys

from api18 import load
from intervene22 import evaluate
from study20 import atomic_json


def table(folder):
    with (folder / "summary.csv").open(newline="") as f:
        return {r["run"]:r for r in csv.DictReader(f)}


def binding(action, config, folder):
    p = subprocess.run([sys.executable,"-I","-B",Path(__file__).with_name("bind22.py"),
                        action,config,folder],text=True,capture_output=True)
    if p.returncode:
        raise ValueError(p.stderr.strip().splitlines()[-1])
    if action=="deploy":
        return json.loads(p.stdout)


def select(folder, decision):
    budget = decision["budget"]
    reasons = decision.get("reasons",[])
    blockers = set(reasons)-{"tie_on_cost_and_drain","no_qualified_arm"}
    if blockers:
        state = "incomparable"
        if "need_cards_pages_cost_nano_and_rates" in blockers:
            state = "unpriced" if load(folder/"study.json")["rates"] is None else "missing_budget"
        return dict(decision=state, reasons=reasons, budget=budget, selected=None, ties=[])
    options = {k:r for k,r in table(folder).items() if int(r["intervention"]) == 0}
    good = {k:r for k,r in options.items() if not decision["arms"][k]["excluded"]
            and int(r["unsuccessful"])==0}
    score = {k:(int(r["cost_nano"]),int(r["drained_ns"])) for k,r in good.items()}
    best = min(score.values(), default=None)
    ties = [k for k,v in score.items() if v==best]
    return dict(decision="infeasible" if not ties else "tie" if len(ties)>1 else "optimal",
                selected=ties[0] if len(ties)==1 else None, ties=ties, budget=budget,
                objective="min cost then drain, all objectives and no failures")


def paired(spec, base, out, resume, max_new):
    if set(spec) != {"kind","study","impact"}:
        raise ValueError("paired requires study and impact, with budget in the study")
    point = spec["impact"]
    if set(point) != {"cell","id","attempt","worker"} or any(
            type(point[k]) is not int or point[k]<0 for k in ("id","attempt","worker")):
        raise ValueError("impact requires cell and nonnegative integer id, attempt, worker")
    name = point["cell"]
    config = (base/spec["study"]).resolve()
    if max_new is not None and (type(max_new) is not int or max_new<1):
        raise ValueError("max_new must be a positive number of unforced policies")
    limits = [] if max_new is None else ["--limit", max_new]
    policies = out/"policies"
    if resume:
        binding("inspect",config,policies)
        meta = load(policies/"manifest.json")
        argv = ["read",policies] if meta["complete"] else ["resume",policies,*limits]
    else:
        argv = ["run",config,policies,*limits]
    receipt = evaluate(argv)
    atomic_json(out/"policies.json", receipt)
    files = ["policies.json", "policies/manifest.json"]
    if receipt["status"] == "paused":
        return dict(status="partial",decision="partial",selected=None,done=receipt["done"]), files
    files.append("policies/summary.csv")
    if (policies/"choice.json").exists():
        files.append("policies/choice.json")
    fixed = load(policies/"study.json")
    if any("branch" in c or "target" in c for c in fixed["runs"].values()):
        raise ValueError("declare only unforced policies before the intervention")
    deployment = binding("deploy",config,policies)
    atomic_json(out/"deployment.json",deployment)
    files.append("deployment.json")
    arms = {}
    for method in ("fork","replay"):
        root = out/method
        cell = dict(fixed["runs"][name],branch=method,target=[point["id"],point["worker"]],
                    attempt=point["attempt"])
        if method=="fork":
            cell["share_prefix"] = True
        expected = dict(fixed,runs={name:cell})
        if fixed["rates"] is not None:
            expected["rates"] = {name:fixed["rates"][name]}
        if resume and root.exists():
            if load(root/"study.json")!=expected:
                raise ValueError(f"{method} study differs from requested intervention or unforced inputs")
            action = "read" if load(root/"manifest.json")["complete"] else "resume"
            arms[method] = evaluate([action,root])
        else:
            arms[method] = evaluate(["impact",policies/"study.json",root,name,point["id"],point["attempt"],
                                     point["worker"],"--method",method])
        if load(root/"study.json")!=expected:
            raise ValueError(f"{method} study differs from frozen unforced inputs")
        effect = arms[method]["pairs"][name]
        if list(effect["cut"][1:])!=[point["id"],point["attempt"]] or effect["target_p"]!=point["worker"]:
            raise ValueError(f"{method} receipt has a different intervention point")
        atomic_json(out/(method+".json"),arms[method])
        files.extend([method+".json",method+"/manifest.json",method+"/summary.csv"])
    audit = evaluate(["equivalent",out/"fork",out/"replay"])
    atomic_json(out/"equivalence.json",audit)
    files.append("equivalence.json")
    pair = table(out/"fork")
    before, after = pair[name+".base"], pair[name+".changed"]
    baseline = table(policies)[name]
    diff = [k for k in baseline if k!="run" and baseline[k]!=before[k]]
    if diff:
        raise ValueError(f"baseline differs from unforced study at {diff[0]}")
    effect = arms["fork"]["pairs"][name]
    rows = effect["requests"]
    impact = dict(point=point, cut=effect["cut"], eligible_for_deployment=False,
                  affected=[r["id"] for r in rows if r["delta_ns"] or r["base"]!=r["case"]],
                  joint_ok=[int(r["joint_ok"]) for r in (before,after)],
                  drained_ns=[int(r["drained_ns"]) for r in (before,after)],
                  first_per_table=[dict(table=r["table"],row=r["row"],event_ns=r["event_ns"])
                                   for r in effect["records"]])
    return dict(status="complete",**select(policies,deployment),impact=impact,
                matched_files=audit["matched_files"],package_id=receipt["package_id"]),files
