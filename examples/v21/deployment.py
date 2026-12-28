"""Compare unforced online policies on one frozen workload and one tariff."""
from collections import Counter, defaultdict
from pathlib import Path

import study
from research_api import receipt
from runstate import clock_name, seal
from sf_budget import limiting_objective

POLICY = ("online","selector","cache","wire_routes","pd_pages","borrow","redirect",
          "single_proposal","idle")
SPLIT = ("branch","target","attempt","share_prefix","defer_suffix")
GOAL = ("root","terminal","tenant","model_limit_ns","end_limit_ns")


def settings(cfg):
    return {k:v for k,v in cfg.items() if k not in POLICY+SPLIT}


def policy(cfg):
    visible = {k:cfg[k] for k in POLICY if k in cfg}
    visible.setdefault("online",["builtin",0,0])
    for k in ("redirect","single_proposal","idle"):
        if not visible.get(k):
            visible.pop(k,None)
    return visible


def binding(root,label):
    return root/"results"/Path(*label.split("."))


def dispatch_index(path):
    data = {}
    for r in study.rows(path,"decisions"):
        k = int(r["id"]),int(r["attempt"])
        if k in data:
            raise ValueError(f"{path}: repeated logical attempt {k}")
        data[k] = {field:int(r[field]) for field in
                   ("dispatch_id","send_ns","sample_ns","proposed_instance","actual_instance")}
        data[k]["action"] = r["action"]
    return data


def routing(left,right):
    # IDs are local addresses. Pair by logical request and model attempt.
    def first(reason):
        if not reason:
            return []
        t = min(r["event_ns"] for r in reason)
        return [r for r in reason if r["event_ns"]==t]

    visible,assigned,one_sided = [],[],[]
    for key in sorted(left.keys() | right.keys()):
        a,b = left.get(key),right.get(key)
        change = dict(id=key[0],attempt=key[1],base=a,case=b,
                      event_ns=min(r["send_ns"] for r in (a,b) if r is not None))
        if a is None or b is None:
            one_sided.append(change)
            continue
        if any(a[k]!=b[k] for k in ("send_ns","sample_ns","proposed_instance","action")):
            visible.append(change)
        if a["actual_instance"]!=b["actual_instance"]:
            assigned.append(change)
    return dict(first_decision=first(visible),first_assignment=first(assigned),
                first_unpaired=first(one_sided),unpaired=len(one_sided),reassigned=len(assigned))


def comparison_tables(root,anchor,reports):
    """Reuse committed global and sibling differences only for their original ordered pair."""
    known = {}
    if "differences.json" in reports:
        for name,rows in study.read_json(root/"differences.json").items():
            known[anchor,name] = rows
    if "interventions.json" in reports:
        for name,rows in study.read_json(root/"interventions.json").items():
            known[name.partition(".")[0]+".base",name] = rows
    losses = defaultdict(Counter)
    if "losses.csv" in reports:
        for row in study.rows(root,"losses"):
            losses[row["reference"],row["run"]][row["loss"]] += 1
    return known,losses


def compare(root,baseline,label,left,known,losses):
    # Each table has its own emission order. A row in one table is not a
    # causal predecessor of the other tables at the same timestamp.
    a,b = binding(root,baseline),binding(root,label)
    pair = (baseline,label)
    if pair in known:
        records = known[pair]
        counts = losses[pair]
    else:
        records = study.first_differences(a,b)
        counts = Counter(row["loss"] for row in study.paired(a,b) if row["loss"])
    times = [r["event_ns"] for r in records if r["event_ns"] is not None]
    first = min(times,default=None)
    return dict(against=baseline,source="committed" if pair in known else "arm_tables",
                first_ns=first,first_rows=[r for r in records if r["event_ns"]==first],
                routing=routing(left,dispatch_index(b)),
                changed_tables=[r["table"] for r in records],losses=dict(counts))


def charge(path, label, rates, summary):
    """Reconcile card time and money at worker granularity, once per allocation."""
    groups = set()
    cards = pages = total = 0
    for r in study.rows(path,"allocation"):
        worker = r["stage"]+r["worker"]
        if worker in groups or worker not in rates:
            raise ValueError(f"{label}: duplicated or unpriced worker {worker}")
        groups.add(worker)
        n = int(r["ranks"])
        duration = int(r["allocated_ns"])
        if duration!=int(summary["drained_ns"]) or n*duration!=int(r["card_ns"]):
            raise ValueError(f"{label}: card-time mismatch at {worker}")
        cards += n
        pages += int(r["configured_pages"])
        total += n*duration*rates[worker]
    if not groups or groups!=rates.keys():
        raise ValueError(f"{label}: incomplete worker rates or allocation")
    actual = dict(cards=cards,pages=pages,cost_nano=total)
    if cards*int(summary["drained_ns"])!=int(summary["card_ns"]) or any(
            int(summary[k])!=v for k,v in actual.items()):
        raise ValueError(f"{label}: allocation differs from summary")
    return actual


def decide(results, reference, others):
    root = results.directory
    origin = receipt(results)
    if not results.complete:
        return dict(**origin,status="refused",reason="incomplete_study",selected=None)
    spec = study.read_json(root/"study.json")
    configs, budget, rates = spec["runs"],spec["budget"],spec["rates"]
    rows_by_arm = list(study.rows(root,"summary"))
    expected = [name+suffix for name,cfg in configs.items()
                for suffix in ((".base",".changed") if cfg.get("branch") else ("",))]
    if [r["run"] for r in rows_by_arm]!=expected:
        raise ValueError("missing, reordered or duplicate committed arm")
    summary = {r["run"]:r for r in rows_by_arm}
    if reference not in summary or int(summary[reference]["intervention"]):
        raise ValueError("choose an unforced reference arm, including .base for a branch")
    labels = [reference,*(others or [k for k in summary if k!=reference])]
    if len(set(labels))!=len(labels) or set(labels)-summary.keys():
        raise ValueError(f"choose distinct, committed arms from {list(summary)}")
    reports = study.read_json(root/"manifest.json")["reports"]
    known,losses = comparison_tables(root,next(iter(summary)),reports)
    first = reference.partition(".")[0]
    cfg0 = configs[first]
    path0 = binding(root,reference)
    model0 = study.model_key(path0)
    decisions0 = dispatch_index(path0)
    report = dict(**origin,reference=reference,budget=budget,clock=clock_name(cfg0),
                  rule="all_fixed_objectives_then_min_cost_nano_then_min_drained_ns",
                  status="refused",selected=None,arms={},comparisons={})
    problems = []
    if set(budget)!={"cards","pages","cost_nano"} or rates is None:
        problems.append("need_cards_pages_cost_nano_and_rates")
    reference_goals = None
    policies = set()
    eligible = {}
    for label in labels:
        run = label.partition(".")[0]
        path = binding(root,label)
        cfg = configs[run]
        summary_row = summary[label]
        forced = bool(int(summary_row["intervention"]))
        if forced!=(cfg.get("target") is not None and not label.endswith(".base")):
            raise ValueError(f"{label}: intervention status differs from frozen configuration")
        from policy_review import verify_arm
        verify_arm(path,label,cfg,summary_row)
        rows = list(study.rows(path,"slo"))
        goals = [tuple(r[k] for k in GOAL) for r in rows]
        if reference_goals is None:
            reference_goals = goals
        passed = sum(int(r["joint_ok"]) for r in rows)
        if (passed,len(rows))!=(int(summary_row["joint_ok"]),int(summary_row["objectives"])):
            raise ValueError(f"{label}: objective count differs from summary")
        row = dict(policy=policy(cfg),config_sha256=seal(cfg),forced=forced,
                   joint_ok=passed,objectives=len(rows),drained_ns=int(summary_row["drained_ns"]),
                   limiting=limiting_objective(rows),excluded=[])
        report["arms"][label] = row
        if rates is not None:
            usage = charge(path,label,rates[run],summary_row)
            row.update(usage,over={k:usage[k]-v for k,v in budget.items() if usage[k]>v})
            if row["over"]:
                row["excluded"].append("over_budget")
        changed = [k for k in sorted(settings(cfg0).keys() | settings(cfg).keys())
                   if cfg.get(k)!=cfg0.get(k)]
        if label!=reference and study.model_key(path)!=model0:
            changed.append("model_or_precision")
        if rates is not None and rates[run]!=rates[first]:
            changed.append("rates")
        if goals!=reference_goals:
            changed.append("objective_identity_or_multiplicity")
        if changed:
            row["incompatible"] = changed
            row["excluded"].append("not_same_experiment")
            if not forced:
                problems.append("incompatible_policies")
        if forced:
            row["excluded"].append("forced_intervention")
        if not goals:
            row["excluded"].append("no_objectives")
        elif passed!=len(rows):
            row["excluded"].append("missed_objective")
        if cfg.get("select_output") or not cfg.get("steps"):
            row["excluded"].append("need_detailed_steps")
            if not forced:
                problems.append("need_detailed_steps")
        if not forced and not changed:
            policies.add(seal(row["policy"]))
        if label!=reference and (not changed or (forced and cfg.get("branch"))):
            baseline = run+".base" if forced and cfg.get("branch") else reference
            left = decisions0 if baseline==reference else dispatch_index(binding(root,baseline))
            report["comparisons"][label] = compare(root,baseline,label,left,known,losses)
        if not row["excluded"] and rates is not None:
            eligible[label] = (row["cost_nano"],row["drained_ns"])
    if len(policies)<2:
        problems.append("need_distinct_unforced_policies")
    if not reference_goals:
        problems.append("no_objectives")
    if not eligible:
        problems.append("no_qualified_arm")
    if not problems:
        best = min(eligible.values())
        winners = [label for label,value in eligible.items() if value==best]
        if len(winners)==1:
            report.update(status="selected",selected=winners[0])
        else:
            problems.append("tie_on_cost_and_drain")
            report["tied"] = winners
    if problems:
        report.update(reason=problems[0],reasons=list(dict.fromkeys(problems)))
    if receipt(results)!=origin:
        raise ValueError("snapshot changed during comparison")
    return report
