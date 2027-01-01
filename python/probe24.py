"""Rank one future measurement for the Y completion deadline. No device access."""
import argparse,json,sys
from itertools import combinations_with_replacement,product
from pathlib import Path
if __name__=="__main__":sys.path.insert(0,str(Path(__file__).resolve().parent))
from bridge24 import project

TOOL=5_000_000
PROBES=("x","y","xy")

def completion(a,policy,lag):
    x,p,q,d=a["isolated_last_ns"],a["p_ns"],a["outlet_ns"],a["decoder_ns"]
    second_p=max(p,lag)+p
    if policy=="pages":return x+max(second_p-p,a["serialized_ns"],d)
    # X is ready but not computing yet when the receiver picks Y.
    if policy=="step" and second_p<=p+q:return x+max(q,d)
    return max(x,second_p)+q+d

def hypotheses(profile,target,n,first_token,d_reservation,y_at_ns,jitter):
    rows=[]
    for method in ("staged","pooled"):
        z=project(profile,target,n,method,first_token,d_reservation,y_at_ns)
        if z["status"]!="synthetic":return z
        for name,a in z["charges"].items():
            x=a["isolated_last_ns"]
            y=completion(a,d_reservation,y_at_ns)
            lo=max(0,y_at_ns-jitter);hi=y_at_ns+jitter
            if hi>=800_000_000:return dict(status="refused",reason="Y_may_follow_W")
            edge=a["outlet_ns"]
            spans=[(lo,hi)]
            if d_reservation=="step" and edge>=a["p_ns"] and lo<=edge<hi:
                spans=[(lo,edge),(edge+1,hi)]
            windows=[[completion(a,d_reservation,l),completion(a,d_reservation,h)] for l,h in spans]
            rows.append(dict(model=method+"/"+name,x=x,y=y,release_ns=y+TOOL,y_segments_ns=windows))
    return dict(status="synthetic",rows=rows)

def intervals(r,k):
    return [(r["x"],r["x"])] if k=="x" else r["y_segments_ns"]

def matches(r,mode,point,radius):
    return all(any(lo-radius<=a<=hi+radius for lo,hi in intervals(r,k)) for k,a in zip(mode,point))

def distance(r,s,k):
    return min(max(a-d,c-b,0) for a,b in intervals(r,k) for c,d in intervals(s,k))

def assess(rows,mode,radius,drift,pairs,budget):
    # Independent closed intervals per timestamp. A maximum overlap contains
    # a lower corner formed by one of the active boxes on each coordinate.
    worst=0
    for point in product(*[{lo-radius for v in rows for lo,_ in intervals(v,k)} for k in mode]):
        possible={i for i,r in enumerate(rows) if matches(r,mode,point,radius)}
        worst=max(worst,sum(i in possible and j in possible for i,j in pairs))
    distances=[max(distance(rows[i],rows[j],k) for k in mode) for i,j in pairs]
    cut=sum(d>2*radius for d in distances)
    cost=max(intervals(r,mode[-1])[-1][1] for r in rows)+drift
    emax=(min(distances)-1)//2-drift
    return dict(record=mode,cost_ns=cost,within_budget=budget is None or cost<=budget,
                guaranteed=worst==0,worst_remaining=worst,separated=cut,
                max_readout_ns=emax if emax>=0 else None)

def plan(profile,target,tokens,*,error_ns,drift_ns=0,deadline_ns=800_000_000,budget_ns=None,
         observation=None,first_token="P",d_reservation="pages",y_at_ns=0,jitter_ns=0):
    for t in (error_ns,drift_ns,jitter_ns,deadline_ns,budget_ns if budget_ns is not None else 0):
        if type(t) is not int or t<0:raise ValueError("nonnegative integer ns required")
    z=hypotheses(profile,target,tokens,first_token,d_reservation,y_at_ns,jitter_ns)
    if z["status"]!="synthetic":return z
    radius=error_ns+drift_ns;rows=z["rows"]
    binding=dict(schema="ServeFold.probe24/1",profile=profile["content"],tokens=tokens)
    if first_token=="D":binding["first_token"]="D"
    if d_reservation!="pages":binding["d_reservation"]=d_reservation
    if y_at_ns:binding["y_at_ns"]=y_at_ns
    if jitter_ns:binding["jitter_ns"]=jitter_ns
    if observation is not None:
        record=observation["record"]
        if (any(type(observation.get(k))!=type(v) or observation[k]!=v for k,v in binding.items())
                or record not in PROBES or set(observation)!=(set(binding)|{"record"}|set(record))):
            return dict(status="refused",reason="wrong_probe_identity_or_fields")
        if any(type(observation[k]) is not int or observation[k]<0 for k in record):
            raise ValueError("expected integer model completion times in ns")
        point=[observation[k] for k in record]
        rows=[r for r in rows if matches(r,record,point,radius)]
        if not rows:return dict(status="refused",reason="no_compatible_clock",binding=binding)
    bounds=[(max(0,s[0][0]-drift_ns)+TOOL,s[-1][1]+TOOL+drift_ns) for s in (r["y_segments_ns"] for r in rows)]
    lo=min(a for a,_ in bounds);hi=max(b for _,b in bounds)
    pairs=[(i,j) for i,j in combinations_with_replacement(range(len(rows)),2)
           if min(bounds[i][0],bounds[j][0])<=deadline_ns<max(bounds[i][1],bounds[j][1])]
    out=dict(status="conditional",binding=binding,error_ns=error_ns,drift_ns=drift_ns,deadline_ns=deadline_ns,
             budget_ns=budget_ns,tool_ns=TOOL,release_ns=[lo,hi],hypotheses=rows,cross_pairs=len(pairs),
             measured_online=False,next_probe=None,probes=[])
    if not pairs:return out|dict(decision="within" if hi<=deadline_ns else "late",reason="clock_consensus")
    candidates=[assess(rows,m,radius,drift_ns,pairs,budget_ns) for m in PROBES]
    def rank(v):
        return (v["worst_remaining"],-v["separated"],v["cost_ns"],len(v["record"]))
    options=[p for p in candidates if p["within_budget"] and p["worst_remaining"]<len(pairs)]
    chosen=min(options,key=rank) if options else None
    reason=("separates_decisions" if chosen["guaranteed"] else "reduces_ambiguity") if chosen else (
        "over_budget" if any(p["worst_remaining"]<len(pairs) for p in candidates) else "unresolved_at_tolerance")
    return out|dict(decision="unresolved",reason=reason,probes=candidates,next_probe=chosen)

def cli(argv):
    ap=argparse.ArgumentParser(description=__doc__)
    load=lambda x:json.loads(Path(x).read_bytes())
    ap.add_argument("profile",type=load);ap.add_argument("target",type=load);ap.add_argument("tokens",type=int)
    ap.add_argument("--error-ns",type=int,required=True);ap.add_argument("--drift-ns",type=int,default=0)
    ap.add_argument("--deadline-ns",type=int,default=800_000_000)
    ap.add_argument("--budget-ns",type=int);ap.add_argument("--observation",type=load)
    ap.add_argument("--first-token",choices=("P","D"),default="P")
    ap.add_argument("--d-reservation",choices=("pages","slots","step"),default="pages")
    ap.add_argument("--y-at-ns",type=int,default=0)
    ap.add_argument("--jitter-ns",type=int,default=0)
    print(json.dumps(plan(**vars(ap.parse_args(argv)))))
    return 0
if __name__=="__main__":raise SystemExit(cli(sys.argv[1:]))
