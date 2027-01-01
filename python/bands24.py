"""Share one measured arm across several SLOs of the same fixed workload."""
import argparse
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from device24 import digest
from recommend24 import forecast, nominal, apply_limits, measured, RULES
from prepared24 import metrics

SIMPLE = ("urgent", "ready", "long")


def plan(samples,target,window,limits,*,one=False):
    if not isinstance(limits,list) or not limits:
        raise ValueError("expected a nonempty array of TTFT and last-token limits")
    # One event execution per price scenario. Deadlines classify the outputs
    # afterwards and must never enter a scheduling key.
    if one:
        point = nominal(samples,target,window)
        if point["status"] != "forecast":
            return point
        physical = {k:v for k,v in window.items() if k not in ("ttft_ns","e2e_ns")}
    else:
        state = forecast(samples,target,window)
        if state["status"] != "priced":
            return state
        physical = state["physical"]
    binding = digest(dict(scope="prepared-band/1",window=physical,target=target,samples=digest(samples)))
    bands = []
    seen = set()
    for pair in limits:
        if (not isinstance(pair,list) or len(pair)!=2 or any(type(x) is not int or x<0 for x in pair)
                or tuple(pair) in seen):
            raise ValueError("expected unique [ttft_ns, e2e_ns] pairs")
        seen.add(tuple(pair))
        query = physical | dict(ttft_ns=pair[0],e2e_ns=pair[1])
        if one:
            bands.append(dict(query=query))
        else:
            bands.append(dict(query=query,evaluation=apply_limits(state,query)))
    if one:
        counts = {r:sum(not metrics(b["query"],point["arms"][r]["events"])["bad"]
                        for b in bands) for r in SIMPLE}
        return dict(status="planned",binding=binding,bands=bands,coverage=counts)
    return dict(status="planned",binding=binding,bands=bands)


def classify(frozen, seen):
    decisions = []
    requests = {}
    if "coverage" in frozen:
        counts = frozen["coverage"]
        arm = max(SIMPLE,key=counts.get)
        for b in frozen["bands"]:
            w = b["query"]
            passed = bool(seen) and not measured(w,seen[arm])["bad"]
            decisions.append(dict(ttft_ns=w["ttft_ns"],e2e_ns=w["e2e_ns"],deploy=arm if passed else None,
                                  reason="observed_pass" if passed else "observed_fail" if seen else "unmeasured"))
        ticket = dict(schema="ServeFold.bands24/1",binding=frozen["binding"],arm=arm,unit="ns")
        return decisions,None if seen else dict(ticket=ticket,nominal_counts=counts)
    for row in frozen["bands"]:
        w,z = row["query"],row["evaluation"]
        remaining = [r for r in z["rank"] if r not in seen]
        actual = {r:measured(w,obs) for r,obs in seen.items()}
        passed = [r for r,m in actual.items() if not m["bad"]]
        certified = [r for r in remaining if z["arms"][r]["supported"] == z["scenarios"]]
        suspects = [r for r in remaining if z["arms"][r]["supported"]]
        pick = None
        if passed:
            pick = min(passed,key=lambda r:(actual[r]["priority"],RULES.index(r)))
            reason = "observed_pass"
        elif certified:
            pick = certified[0]
            reason = "all_price_scenarios_pass"
        elif suspects:
            reason = "mixed_evidence"
            for r in suspects:
                requests.setdefault(r,[]).append(dict(index=len(decisions),critical=z["arms"][r]["worst"]))
        else:
            reason = "no_supported_arm_remaining"
        decisions.append(dict(ttft_ns=w["ttft_ns"],e2e_ns=w["e2e_ns"],deploy=pick,reason=reason))
    if not requests:
        return decisions,None
    arm = min(requests,key=lambda r:(-len(requests[r]),SIMPLE.index(r)))
    ticket = dict(schema="ServeFold.bands24/1",binding=frozen["binding"],arm=arm,unit="ns")
    return decisions,dict(ticket=ticket,targets=requests[arm])


def review(frozen, observations=()):
    if frozen["status"] != "planned":
        if observations:
            raise ValueError("measurements outside the supported scope")
        return frozen
    seen = {}
    paid = 0
    decisions,request = classify(frozen,seen)
    for obs in observations:
        if not request or obs.get("ticket") != request["ticket"]:
            raise ValueError("observation differs from the proposed window or arm")
        arm = request["ticket"]["arm"]
        seen[arm] = obs["events"]
        paid += measured(frozen["bands"][0]["query"],seen[arm])["cost_ns"]
        decisions,request = classify(frozen,seen)
    return dict(status="review",scope="prepared",hardware_guarantee=False,results=decisions,
                observed=list(seen),spent_ns=paid,next_run=request)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    load = lambda path: json.loads(Path(path).read_bytes())
    for k in ("samples","target","window","limits"):
        p.add_argument(k,type=load)
    p.add_argument("--observed",action="append",type=load,default=[])
    p.add_argument("--one",action="store_true",help="check one candidate with maximum nominal coverage")
    a = p.parse_args()
    try:
        print(json.dumps(review(plan(a.samples,a.target,a.window,a.limits,one=a.one),a.observed),indent=2))
    except ValueError as e:
        p.error(str(e))


if __name__ == "__main__":
    main()
