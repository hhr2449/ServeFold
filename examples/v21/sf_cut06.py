"""Optional F06. Pre-proposal data only. No Results, actuals or suffix imports."""
from hashlib import sha256
import json

from sf_predecision import visible, assess, _bounds, _minus, _profiles


def _seal(data):
    return sha256(json.dumps(data,sort_keys=True,separators=(",",":"),
                             ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def capture(view, tail_before_ns, *, period_ns, delay_ns, prefix_id):
    """Only fields already delivered by report(), never the native pre-report image."""
    if not isinstance(prefix_id,str) or not prefix_id.strip():
        raise ValueError("need a public prefix identifier")
    decision = visible(view,tail_before_ns,period_ns=period_ns,delay_ns=delay_ns)
    cut = decision["cut"]
    public = {k:v for k,v in cut.items() if k not in ("period_ns","delay_ns","tail_before_ns")}
    frame = dict(phase="post_report_pre_proposal",prefix_id=prefix_id,view=public,
                 period_ns=period_ns,delay_ns=delay_ns,tail_before_ns=list(tail_before_ns))
    return dict(frame,frame_id=_seal(frame),proposals={k:decision[k] for k in ("least","residual")},
                release_domain=decision["hidden_counts"])


def _check(snapshot):
    current = capture(snapshot["view"],snapshot["tail_before_ns"],
                      period_ns=snapshot["period_ns"],delay_ns=snapshot["delay_ns"],
                      prefix_id=snapshot["prefix_id"])
    if current!=snapshot:
        raise ValueError("changed or enriched pre-proposal frame")


def from_prefix(confirmed, view, *, period_ns, delay_ns, workers=2):
    """From G05 residual RESET and accepted earlier assignments only."""
    tails = [0]*workers
    history = []
    last = 0
    for prior,proposed,actual in confirmed:
        step = visible(prior,tails,period_ns=period_ns,delay_ns=delay_ns)
        cut = step["cut"]
        offered = dict(cut["offered"])
        if (cut["dispatch_id"]!=len(history) or cut["send_ns"]<last or
                proposed!=step["residual"] or actual not in offered):
            raise ValueError("different confirmed residual prefix")
        last = cut["send_ns"]
        history.append((cut,proposed,actual))
        for p,n in offered.items():
            if n==0:
                tails[p] = 0
        prompt = cut["prompt"]
        tails[actual] = min((1<<63)-1,max(tails[actual],last)+prompt*(prompt+1)//2)
    current = capture(view,tails,period_ns=period_ns,delay_ns=delay_ns,
                      prefix_id=_seal(["G05.residual",workers,period_ns,delay_ns,history]))
    if current["view"]["dispatch_id"]!=len(history) or current["view"]["send_ns"]<last:
        raise ValueError("missing history or current dispatch out of order")
    return current


def _refuse(snapshot,reason,**extra):
    return dict(scope="predecision",frame_id=snapshot["frame_id"],status="refused",
                selected=None,reason=reason,**extra)


def _evaluate(snapshot,plan,worker=None,value=None,fee=0):
    """Re-use F05's full cover checks before conditioning on a single coordinate."""
    p = dict(plan)
    readings = None
    if worker is not None:
        # An earlier positive event proves a count *at* the current cut
        # only with the G06 single-unfinished proof. Keep raw times separately.
        name = "g06_current_count"
        p["observations"] = {name:dict(kind="unlock_count",axis=f"unreported:{worker}",
                                         ready_ns=snapshot["view"]["send_ns"],error=0)}
        readings = {name:value}
        budget = p["budget"]
        if fee>budget["cost_nano"]:
            return _refuse(snapshot,"observation_over_budget")
        p["budget"] = dict(budget,cost_nano=budget["cost_nano"]-fee)
    return assess(snapshot["view"],snapshot["tail_before_ns"],p,readings=readings,
                  period_ns=snapshot["period_ns"],delay_ns=snapshot["delay_ns"])


def hypotheses(snapshot,plan):
    """Freeze a named forecast separately from the public dispatch frame."""
    _check(snapshot)
    if not plan:
        return _refuse(snapshot,"missing_forecast")
    if (not plan.get("groups") or not plan.get("budget") or
            any(plan["budget"].get(k) is None for k in ("cards","pages","cost_nano")) or
            any(g is None or len(g)!=3 or None in g for g in plan["groups"].values())):
        return _refuse(snapshot,"resource_unknown")
    # No inherited permission to issue arbitrary F05 probes. The adapter
    # only accepts the independently delivered G06 signal in decide().
    declared = dict(plan,observations={})
    info = _evaluate(snapshot,declared)
    if "cells" not in info and info["status"]!="selected":
        return _refuse(snapshot,info["reason"],assessment=info)
    return dict(scope="hypotheses",frame_id=snapshot["frame_id"],
                plan_id=_seal([snapshot["frame_id"],plan]),source=plan["source"],
                assessment=info,candidates=sorted(plan["policies"]),
                possible_best=info["possible_best"],affected=info["affected"])


def decide(snapshot,plan=None,*,worker=1,plan_id=None,declaration=None,report=None):
    """Issue a separate prior decision. Only G06 can admit a raw external signal."""
    base = hypotheses(snapshot,plan)
    if base["scope"]!="hypotheses":
        return base
    key = base["plan_id"]
    if plan_id!=key and (plan_id is not None or declaration is not None or report is not None):
        return _refuse(snapshot,"different_or_missing_prior",plan_id=key)
    initial = base["assessment"]
    if declaration is None and report is None:
        received = dict(status="absent",reason="no_independent_channel",reading=None)
    else:
        from g06_signal import observe
        received = observe(snapshot["view"],prefix_id=snapshot["prefix_id"],worker=worker,
                           declaration=declaration,report=report)
    info = dict(plan_id=key,signal=received,prior_reason=initial["reason"],
                proposals=snapshot["proposals"])
    if received["status"]=="absent":
        outcome,fee = initial,0
    elif received["status"]=="available":
        r = received["reading"]
        v = snapshot["view"]
        axis = f"unreported:{worker}"
        if (r["prefix_id"]!=snapshot["prefix_id"] or r["worker"]!=worker or
                any(v[k]!=r[k] for k in ("dispatch_id","id","attempt","send_ns","sample_ns"))):
            return _refuse(snapshot,"signal_cut_mismatch",**info)
        if not r["passive"] or r["moves_time"] or r["contends"]:
            return _refuse(snapshot,"new_cut_or_resource_model_required",**info)
        fee = r["cost_nano"]
        if type(fee)!=int or fee<0:
            return _refuse(snapshot,"resource_unknown",**info)
        if axis not in snapshot["release_domain"] or not (
                r["before_proposal"] and r["covered_ns"]<=r["received_ns"]<=v["send_ns"]):
            return _refuse(snapshot,"signal_not_visible",**info)
        outcome = _evaluate(snapshot,plan,worker,r["value"],fee)
    else:
        failure = {"unknown_observation_cost":"resource_unknown",
                   "observation_changes_cut":"new_cut_or_resource_model_required",
                   "wrong_time_or_receiver_order":"signal_not_visible",
                   "incomplete_current_report":"incomplete_coverage"}
        return _refuse(snapshot,failure.get(received["reason"],"signal_refused"),**info)
    selected = outcome["selected"]
    total = None
    if selected is not None:
        lo,hi = outcome["simple"]["arms"][selected]["cost_nano"]
        total = [lo+fee,hi+fee]
    gap = (outcome.get("observations") or {}).get("missing_exact_axes")
    if selected is not None:
        boundary = "invariant_under_forecast"
    elif gap and all(k.startswith("unreported:") for k in gap):
        boundary = "control_not_identified"
    elif outcome["reason"] in ("observation_over_budget","no_qualified_arm"):
        boundary = "infeasible"
    else:
        boundary = outcome["reason"]
    return dict(info,scope="predecision",frame_id=snapshot["frame_id"],
                status=outcome["status"],selected=selected,reason=outcome["reason"],
                boundary=boundary,missing_exact_axes=gap,
                observation_cost_nano=fee,total_selected_cost_nano=total,assessment=outcome)


def receive(snapshot,plan,*,plan_id,confirmed,worker,declaration,packet,proposal_seq):
    """Receiver entry: bind the actual prior assignments before validating a delivery."""
    from g06_signal import bind
    report = None
    if packet is not None:
        report = bind(snapshot,confirmed,packet,proposal_seq=proposal_seq)
    result = decide(snapshot,plan,worker=worker,plan_id=plan_id,
                    declaration=declaration,report=report)
    # G's immutable delivery stays inside the receiver. Archive the public
    # packet and order, never a re-usable object purporting to be delivery.
    result["receiver"] = dict(proposal_seq=proposal_seq,packet=dict(packet) if packet else None,
                              declaration=None if declaration is None else dict(declaration))
    return result


def _cell_profiles(box,plan,rate):
    branch, = [row for row in plan["branches"] if all(
        a<=box[k][0] and box[k][1]<=b for k,(a,b) in row["when"].items())]
    return _profiles(branch["arms"],box,plan["objectives"],rate,plan["budget"])


def information_value(snapshot,plan,*,worker,cost_nano):
    """Ex ante hypothetical complete read. No received value and no recommendation."""
    base = hypotheses(snapshot,plan)
    out = dict(scope="conditional_information_value",frame_id=snapshot["frame_id"],
               selected=None,worker=worker,cost_nano=cost_nano)
    if base["scope"]!="hypotheses":
        return dict(out,state="unavailable",reason=base["reason"])
    out["plan_id"] = base["plan_id"]
    if cost_nano is None:
        return dict(out,state="resource_unknown",reason="missing_collection_charge")
    if type(cost_nano)!=int or cost_nano<0:
        raise ValueError("need a nonnegative charge in cost_nano")
    if snapshot["release_domain"].get(f"unreported:{worker}")!=[0,1]:
        return dict(out,state="unsupported",reason="need_single_stale_assignment")
    report = base["assessment"]
    if "cells" not in report:
        return dict(out,state="unavailable",reason="full_partition_required")
    cells = report["cells"]
    # Require unique oracle and a feasible fixed-action comparator.
    if any(c["selected"] is None for c in cells):
        return dict(out,state="unavailable",reason="nonunique_or_infeasible_world")
    fixed = set.intersection(*(set(c["eligible"]) for c in cells))
    if not fixed:
        return dict(out,state="unavailable",reason="no_feasible_fixed_comparator")
    decisions = {}
    for h in (0,1):
        outcome = _evaluate(snapshot,plan,worker,h)
        if outcome["status"]!="selected":
            return dict(out,state="not_identified",reason="count_alone_insufficient")
        decisions[str(h)] = outcome["selected"]
    rate = report["rate_per_ns"]
    worst = {k:0 for k in sorted(fixed)}
    peak = 0
    for c in cells:
        box = c["box"]
        arms = _cell_profiles(box,plan,rate)
        best = arms[c["selected"]][0]
        peak = max(peak,rate*_bounds(best,box)[1])
        for label in worst:
            gap = _minus(arms[label][0],best)
            worst[label] = max(worst[label],rate*_bounds(gap,box)[1])
    risk = min(worst.values())
    spare = plan["budget"]["cost_nano"]-peak
    return dict(out,state="conditional",requires="complete_exact_passive_same_cut",
                by_reading=decisions,fixed_worst_regret=worst,
                best_fixed_regret=risk,peak_selected_cost_nano=peak,
                budget_room_nano=spare,all_affordable=cost_nano<=spare,
                largest_strictly_better_fee_nano=min(spare,risk-1) if risk else None,
                net_worst_regret_reduction=risk-cost_nano if cost_nano<=spare else None,
                guaranteed_improvement=cost_nano<=spare and cost_nano<risk)


def tool_ambiguity(snapshot):
    """G05 tools analytic counterexample, not a workload or device forecast."""
    _check(snapshot)
    v = snapshot["view"]
    if ((v["dispatch_id"],v["send_ns"],v["sample_ns"],v["prompt"])!=(2,2,0,1)
            or dict(v["offered"])!={0:1,1:1} or snapshot["tail_before_ns"]!=[6,1]):
        return _refuse(snapshot,"different_tools_contract")
    # Hypotheses only: one output per A/B/C, deterministic position
    # clock, FCFS tool, service and timeout 1, one-step successful child.
    cases = []
    for a in (1,2):
        for b in (2,3):
            done = {}
            for role,p in snapshot["proposals"].items():
                send = v["send_ns"]
                model = max(snapshot["tail_before_ns"][p],send)+1
                free = (6+a,1+b)[p]
                start = max(free,model)
                answer = start+2 if start<model+1 else None
                passes = model-send<=5 and answer is not None and answer-send<=7
                done[role] = dict(model_ns=model-send,terminal_ns=None if answer is None
                                  else answer-send,joint_ok=passes)
            cases.append(dict(a_ns=a,b_ns=b,roles=done))
    return dict(scope="synthetic_G05_tools",frame_id=snapshot["frame_id"],
                status="refused",selected=None,reason="same_release_opposite_success",
                assumed_unreported_p1=1,branches=cases)
