"""Selective static launch advice for two prepared KV packets and a local miss."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from device24 import STACK, digest, fit
from prepared24 import RULES, choose, metrics, predict

RECEIPT = "ServeFold.recheck24/1"
FIELDS = (("sent","received","start","verified","published","registered","first","finish","released"),
          ("start","first","finish","released"))
NAMES = ("short", "long", "local")


def blend(a, b, offset, length):
    return {"ns": {k: ((length-offset)*v + offset*b[k] + length//2)//length for k,v in a.items()}}


def scenarios(samples, window):
    """Keep endpoint records from the same run together across all three requests."""
    runs = defaultdict(dict)
    top = []
    for r in samples["samples"]:
        if r["role"] == "P":
            continue
        if r["role"] == "local" and r["tokens"] == 224:
            top.append(r["ns"])
            continue
        name = r["archive"] + "/" + r["id"].rsplit("/", 1)[0]
        row = runs[name]
        key = (r["role"],r["tokens"])
        if key in row:
            raise ValueError("duplicate endpoint within calibration run")
        row[key] = r["ns"]
    if len(top) != 1 or len(runs) < 2:
        raise ValueError("requires paired calibration runs and one local 224 record")
    for name, row in runs.items():
        if row.keys() != {("remote",368),("remote",544),("local",160)}:
            raise ValueError("incomplete calibration run " + name)
        costs = [blend(row["remote",368],row["remote",544],n-368,176) for n in window["kv"]]
        costs.append(blend(row["local",160],top[0],window["local"]-160,64))
        yield name, costs


def worst(w, a):
    return max((v-w[metric+"_ns"], i, metric) for metric in ("ttft","e2e")
               for i,v in enumerate(a[metric]))


def diagnose(w, rule, cases, results):
    high = max(results, key=lambda k:worst(w,results[k]))
    low = min(results, key=lambda k:worst(w,results[k]))
    hi, lo = results[high], results[low]
    delta, i, metric = worst(w,hi)
    info = dict(record=high, reference=low, margin_ns=-delta, request=NAMES[i],
                batch=hi["order"].index(i)+1, metric=metric, order=hi["order"],
                predicted_ns=hi[metric][i], limit_ns=w[metric+"_ns"])
    if delta <= 0 or lo["bad"]:
        return info
    # A one-price intervention reruns the complete event order. It is a
    # measurement priority, never a substitute for measuring the whole arm.
    best = None
    for j in hi["order"]:
        for phase,before in cases[high][j]["ns"].items():
            after = cases[low][j]["ns"][phase]
            if before == after:
                continue
            changed = cases[high].copy()
            changed[j] = {"ns":cases[high][j]["ns"] | {phase:after}}
            alternate = predict(w,changed)["arms"][rule]
            key = worst(w,alternate)[0]
            if best is None or key < best[0]:
                best = (key, dict(request=NAMES[j], batch=hi["order"].index(j)+1, stage=phase,
                                  adverse_ns=before, reference_ns=after, new_margin_ns=-key,
                                  changes_feasibility=not alternate["bad"], new_order=alternate["order"]))
    if best is not None and best[0] < delta:
        info["single_change"] = best[1]
    return info


def nominal(samples, target, w):
    if set(w) != {"target","kv","lag","local","local_at","ttft_ns","e2e_ns"}:
        return dict(status="refused", reason="expected the prepared24 window only")
    if set(target) != set(STACK) or set(samples["target"]) != set(STACK):
        return dict(status="refused", reason="unknown target dimensions")
    return choose(fit(samples),target,w)


def forecast(samples, target, w):
    point = nominal(samples,target,w)
    if point["status"] != "forecast":
        return point
    costs = {"nominal":point["prices"], **dict(scenarios(samples,w))}
    predictions = {"nominal":point["arms"]}
    for label,price in list(costs.items())[1:]:
        predictions[label] = predict(w,price)["arms"]
    return dict(status="priced",samples=digest(samples),target=target,costs=costs,
                physical={k:v for k,v in w.items() if k not in ("ttft_ns","e2e_ns")},predictions=predictions)


def apply_limits(forecast_table, w):
    if forecast_table["status"] != "priced":
        return forecast_table
    if {k:v for k,v in w.items() if k not in ("ttft_ns","e2e_ns")} != forecast_table["physical"]:
        raise ValueError("only service limits can change without re-forecasting")
    costs = forecast_table["costs"]
    predictions = {k:{rule:arm | metrics(w,arm["events"]) for rule,arm in v.items()}
                   for k,v in forecast_table["predictions"].items()}
    point = predictions["nominal"]
    order = sorted(RULES,key=lambda r:(len(point[r]["bad"]),point[r]["priority"]))
    arms = {}
    for r in RULES:
        results = {k:v[r] for k,v in predictions.items()}
        good = sum(not a["bad"] for a in results.values())
        arms[r] = dict(supported=good, nominal_bad=point[r]["bad"],
                       priority=point[r]["priority"], worst=diagnose(w,r,costs,results))
    rank = sorted(RULES,key=lambda r:(-arms[r]["supported"],arms[r]["priority"]))
    return dict(status="evaluated", scope="prepared", hardware_guarantee=False,
                binding=digest(dict(rule=RECEIPT,samples=forecast_table["samples"],window=w,target=forecast_table["target"])),
                scenarios=len(costs), arms=arms, rank=rank, point_rank=order,
                nominal=order[0] if not point[order[0]]["bad"] else None)


def evaluate(samples,target,w):
    return apply_limits(forecast(samples,target,w),w)


def measured(w, events):
    if not isinstance(events,list) or len(events) != 3:
        raise ValueError("three event records required, short, long and local")
    for j,row in enumerate(events):
        if not isinstance(row,dict) or any(type(row.get(k)) is not int for k in FIELDS[int(j==2)]):
            raise ValueError("missing integer timestamps in " + NAMES[j])
    order = sorted(range(3), key=lambda j:events[j]["start"])
    free = 0
    for j in order:
        row = events[j]
        keys = FIELDS[int(j==2)]
        times = [row[k] for k in keys]
        at = w["local_at"] if j==2 else w["lag"][j]
        if (min(times)<at or times!=sorted(times) or row["start"]<free
                or row["first"]<=row["start"] or row["finish"]<=row["first"]):
            raise ValueError("inconsistent service clock for " + NAMES[j])
        free = row["released"]
    return metrics(w,events) | dict(order=order, cost_ns=free)


def decide(evaluation, window, observations=()):
    if evaluation["status"] != "evaluated":
        if observations:
            raise ValueError("cannot use observations on an unsupported window")
        return evaluation
    z = evaluation
    arms, rank = z["arms"], z["rank"]
    choices = [r for r in rank if arms[r]["supported"]]
    robust = [r for r in choices if arms[r]["supported"] == z["scenarios"]]
    picks = []
    spent = 0
    chosen = robust[0] if robust else None
    def ticket(arm):
        return dict(schema=RECEIPT, binding=z["binding"], arm=arm, unit="ns")
    for obs in observations:
        if chosen or not choices or obs.get("ticket") != ticket(choices[0]):
            raise ValueError("observation does not match the next proposed arm and window")
        r = choices.pop(0)
        m = measured(window,obs["events"])
        picks.append(dict(arm=r,**m))
        spent += m["cost_ns"]
        if not m["bad"]:
            chosen = r
    next_run = None
    if chosen:
        reason = "observed_pass" if picks else "all_price_scenarios_pass"
    elif choices:
        r = choices[0]
        reason = "mixed_evidence"
        next_run = dict(ticket=ticket(r), critical=arms[r]["worst"],
                        event_keys=dict(remote=FIELDS[0],local=FIELDS[1]), 
                        record="one complete arm, common origin, events ordered short, long, local")
    else:
        reason = "no_supported_arm_remaining"
    return z | dict(status="recommend" if chosen else "abstain", reason=reason, deploy=chosen,
                    measurements=picks, spent_ns=spent, next_run=next_run)


def explain_run(w, point, run, events):
    """Attribute the observed order first. Then change service or dispatch slack independently."""
    order = run["order"]
    offsets = w["lag"] + [w["local_at"]]
    parts = []
    previous = 0
    for rank,i in enumerate(order,1):
        event, price = events[i], point["prices"][i]["ns"]
        start = ("start","verified","published","registered") if i<2 else ("start",)
        marks = start + ("first","finish","released")
        stages = ("verify","publish","register","first","decode","release") if i<2 else ("first","decode","release")
        intervals = {k:event[b]-event[a] for k,a,b in zip(stages,marks[:-1],marks[1:],strict=True)}
        if i < 2:
            ready = event["received"]
            send_gap = event["sent"] - offsets[i]
            intervals["transfer"] = ready - event["sent"]
        else:
            ready,send_gap = offsets[i],0
        idle = event["start"] - max(previous,ready)
        previous = event["released"]
        parts.append(dict(batch=rank,request=NAMES[i],send_lag_ns=send_gap,idle_ns=idle,
                          delta_ns={k:intervals[k]-price[k] for k in price}))

    def replay(service, schedule):
        when,free = [None]*3,0
        for i,part in zip(order,parts,strict=True):
            price = point["prices"][i]["ns"]
            ns = {k:v+service*part["delta_ns"][k] for k,v in price.items()}
            ready = offsets[i] + ns.get("transfer",0) + schedule*part["send_lag_ns"]
            start = max(free,ready) + schedule*part["idle_ns"]
            first = start + sum(ns.get(k,0) for k in ("verify","publish","register","first"))
            end = first + ns["decode"]
            free = end + ns["release"]
            when[i] = dict(first=first,finish=end)
        a = metrics(w,when)
        return {k:a[k] for k in ("ttft","e2e","bad")}

    if replay(1,1) != {k:run[k] for k in ("ttft","e2e","bad")}:
        raise ValueError("recorded arm does not reconcile")
    return dict(nominal_order=point["arms"][run["arm"]]["order"],observed_order=order,
                pinned_nominal=replay(0,0),service_only=replay(1,0),
                schedule_only=replay(0,1),components=parts)


def recommend(samples, target, window, observations=()):
    table = forecast(samples,target,window)
    result = decide(apply_limits(table,window),window,observations)
    if observations:
        point = dict(arms=table["predictions"]["nominal"],prices=table["costs"]["nominal"])
        for run,obs in zip(result["measurements"],observations,strict=True):
            run["diagnosis"] = explain_run(window,point,run,obs["events"])
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    load = lambda f:json.loads(Path(f).read_bytes())
    for key in ("samples","target","window"):
        p.add_argument(key, type=load)
    p.add_argument("--observed",action="append",type=load,default=[])
    args = p.parse_args()
    try:
        print(json.dumps(recommend(args.samples,args.target,args.window,args.observed),indent=2))
    except ValueError as e:
        p.error(str(e))


if __name__ == "__main__":
    main()
