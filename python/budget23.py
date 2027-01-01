"""Retrospective one- and two-arm audits. A decision reads only the menu and optional first result."""
import argparse,hashlib,json
from itertools import combinations
from pathlib import Path

def rank(d,keys,rules):
    return sorted(keys,key=lambda k:(d[k]["bad"],d[k]["score"],d[k]["paid"],rules.index(k)))

def offers(panel,key):
    z=panel["proposals"][key]
    if "rules" not in panel:
        pages=["144","216","288"]
        def pages_plan(feasible):
            a=next((q for q in pages if feasible(q)),"288")
            return [a,{"144":"216","216":"288","288":"216"}[a]],feasible(a)
        out={m:pages_plan(lambda q:p[q]["slack"]>=0) for m,p in z.items()}
        out["consensus"]=pages_plan(lambda q:all(p[q]["slack"]>=0 for p in z.values()))
        return out|{"cheapest":(["144","216"],True),"largest":(["288","216"],True),
                    "posthoc216":(["216","288"],True)}
    rules=panel["rules"];out={}
    for name,values in z.items():
        order=rank(values,rules,rules)
        out[name]=(order[:2],values[order[0]]["slack"]>=0)
    cheapest=sorted(rules,key=lambda r:z["model"][r]["drain"])
    out["cheapest"]=(cheapest[:2],True)
    for r in rules:
        out["fixed-"+r]=([r,next(x for x in panel["fixed"] if x!=r)],True)
    return out

def decide(panel,key,first_result=None):
    """No measurements in panel. First result has signed slack (ns) and score."""
    z=panel["proposals"][key]
    page="rules" not in panel
    primary="residual" if page else "model"
    (a,b),approved=offers(panel,key)[primary]
    h,j=z[primary][a],z[primary][b]
    # Exploratory fallback. Never inspect a measured second arm to decide whether to run it.
    support=[name for name,p in z.items() if p[b]["slack"]>=0]
    info=dict(first=a,second=b,predicted_deploy=a if approved else None,backup_support=support,
              posthoc_backup=None if first_result is None else bool(support) and first_result["slack"]<0)
    if page:
        flag=any(v[a]["slack"]<0 for v in z.values())
        return info|dict(before=flag,after=None if first_result is None else first_result["slack"]<0,
                         disagree=[m for m,v in z.items() if v[a]["slack"]<0])
    u=panel["calibration"]["U"];v=panel["calibration"]["V"]
    distinct=h["path"]!=j["path"]
    viable=j["slack"]>=-u
    risk=h["slack"]<=u
    before=viable and distinct and (risk or j["score"]-h["score"]<=v)
    after=None
    if first_result is not None:
        after=viable and (first_result["slack"]<0 or (distinct and j["score"]-first_result["score"]<=v))
    return info|dict(before=before,after=after,different=distinct,second_in_range=viable,first_at_risk=risk,
                 first_slack=h["slack"],second_slack=j["slack"],gap=j["score"]-h["score"],U=u,V=v)

def best(d,keys,panel):
    if "rules" in panel:
        pick=rank(d,keys,panel["rules"])[0]
        return pick if d[pick]["slack"]>=0 else None
    return min((k for k in keys if d[k]["slack"]>=0),key=int,default=None)

def check(panel,key,method,mode,measure):
    # The caller gives access to the first observation only after nomination.
    (a,b),approved=offers(panel,key)[method]
    if mode=="zero":return [],a if approved else None
    d={a:measure(a)}
    if mode=="fail":more=d[a]["slack"]<0
    elif mode in ("before","after","posthoc_backup"):
        more=decide(panel,key,None if mode=="before" else d[a])[mode]
    elif mode in ("one","two"):more=mode=="two"
    else:raise ValueError("unknown budget")
    if more:d[b]=measure(b)
    return list(d),best(d,d,panel)

def audit(panel,outcomes):
    fingerprint=hashlib.sha256(json.dumps(outcomes,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    if fingerprint!=panel["truth"]:raise ValueError("outcome digest differs")
    primary="model" if "rules" in panel else "residual"
    totals={};cases={};pairs={}
    for k in panel["proposals"]:
        d=outcomes[k]
        decisions={}
        for method in offers(panel,k):
            modes=["zero","one","two","fail"]
            if method==primary:modes+=["before","after","posthoc_backup"]
            for mode in modes:
                checked,take=check(panel,k,method,mode,d.__getitem__)
                decisions[method+"/"+mode]=dict(checked=checked,deploy=take)
        win=best(d,d,panel)
        def assess(row):
            t=row["deploy"];checked=row["checked"]
            unsafe=t is not None and d[t]["slack"]<0
            score=d[t]["score"]-d[win]["score"] if t and win and not unsafe else None
            return dict(exact=t==win,unsafe=unsafe,miss=t is None and win is not None,
                  usable=t is not None and not unsafe,short=d[t]["short"] if unsafe else 0,
                  worst=d[t]["worst"] if unsafe else 0,regret=score,cost=sum(d[i]["wall"] for i in checked))
        for name,row in decisions.items():
            x=assess(row);row.update(x)
            t=totals.setdefault(name,dict(exact=0,unsafe=0,miss=0,usable=0,short=0,worst=0,comparable=0,regret=0,
                       cost=0,checks=0,second=0))
            for h in ("exact","unsafe","miss","usable","short","cost"):t[h]+=x[h]
            t["worst"]=max(t["worst"],x["worst"])
            t["checks"]+=len(row["checked"]);t["second"]+=len(row["checked"])==2
            if x["regret"] is not None:t["regret"]+=x["regret"];t["comparable"]+=1
        for pair in combinations(sorted(d),2):
            x=assess(dict(checked=pair,deploy=best(d,pair,panel)))
            y=pairs.setdefault("/".join(pair),dict(exact=0,miss=0,cost=0))
            for f in y:y[f]+=x[f]
        a,b=offers(panel,k)[primary][0]
        trigger=decide(panel,k,d[a])
        first=decisions[primary+"/one"]["deploy"];second=decisions[primary+"/two"]["deploy"]
        same=d[a]["path"]==d[b]["path"] and d[a]["tokens"]==d[b]["tokens"]
        gain="unchanged"
        if second!=first:gain="rescue" if not first else "same_path" if same else "improved"
        elif second is None:gain="neither"
        cases[k]=dict(best=win,trigger=trigger,gain=gain,same_path_and_tokens=same,
            second_ns=d[b]["wall"],first_actual_slack=d[a]["slack"],second_actual_slack=d[b]["slack"],
            score_saved=d[a]["score"]-d[b]["score"] if first and second==b else None,decisions=decisions)
    return dict(count=len(cases),summary=totals,posthoc_pairs=pairs,cases=cases)

def run(root):
    p=Path(root);menus=json.loads((p/"budget-menu.json").read_bytes())
    outcomes=json.loads((p/"budget-results.json").read_bytes())
    return {k:audit(v,outcomes[k]) for k,v in menus.items()}

def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def _people(panel,rows):
    k=(panel["rate"]*len(rows)+99)//100
    slacks=[min(panel["ttft"]-a,panel["end"]-b) for a,b in rows]
    order=sorted(range(len(rows)),key=lambda i:-slacks[i])
    def record(i):
        t,e=rows[i]
        return dict(id=i,ttft=t,e2e=e,slack=slacks[i],
                    limit="ttft" if panel["ttft"]-t<=panel["end"]-e else "e2e")
    bad=[i for i,s in enumerate(slacks) if s<0]
    t=sorted(x for x,y in rows)[k-1];e=sorted(y for x,y in rows)[k-1]
    return dict(needed=k,passed=len(rows)-len(bad),bad=bad,boundary=record(order[k-1]),worst=record(order[-1]),
                separate=dict(ttft_k=t,e2e_k=e,passes=t<=panel["ttft"] and e<=panel["end"]))

def explain(root,group,key):
    """Post-trial audit only. Both arms are revealed regardless of the prospective gate."""
    p=Path(root)
    data=json.loads((p/"budget-people.json").read_bytes())
    menu=json.loads((p/"budget-menu.json").read_bytes())
    obs=json.loads((p/"budget-results.json").read_bytes())
    if (_digest(data)!="d899df0de506f9180616a486234c7c1061850cbf305546a9afea942d7795a9dc"
            or _digest(menu)!=data["menu"] or _digest(obs)!=data["results"]):
        raise ValueError("budget evidence differs from the archived individual records")
    panel=menu[group];rows=data["people"][group][key];d=obs[group][key]
    first=decide(panel,key);a,b=first["first"],first["second"]
    reports={}
    for q in (a,b):
        v=rows[q]
        stats={name:_people(panel,z) for name,z in v.items()}
        measured=stats["observed"];predicted=stats["predicted"]
        ids={measured["boundary"]["id"],measured["worst"]["id"],predicted["boundary"]["id"]}
        ids.update(set(predicted["bad"])^set(measured["bad"]))
        focus=[]
        for i in sorted(ids):
            row=dict(id=i,**{name:z[i] for name,z in v.items()})
            if "conditional" in v:
                for name,u,w in [("clock_error","conditional","observed"),("path_error","predicted","conditional")]:
                    row[name]=[x-y for x,y in zip(v[u][i],v[w][i])]
            focus.append(row)
        reports[q]=dict(**stats,focus=focus,wall=d[q]["wall"])
    lost=set(reports[a]["observed"]["bad"]);other=set(reports[b]["observed"]["bad"])
    return dict(group=group,case=key,retrospective=True,unit="ns",first=a,second=b,arms=reports,
                before=first["before"],after=decide(panel,key,d[a])["after"],
                first_arguments=[d[a]["slack"],d[a]["score"]],one=best(d,[a],panel),two=best(d,[a,b],panel),
                cost_two=d[a]["wall"]+d[b]["wall"],recovered=sorted(lost-other),new_misses=sorted(other-lost),
                changed_output=data["changed"][group][key],same_output=d[a]["tokens"]==d[b]["tokens"],
                same_path=d[a]["path"]==d[b]["path"] if "rules" in panel else None)

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("root",type=Path)
    action=p.add_mutually_exclusive_group()
    action.add_argument("--decide",nargs=2,metavar=("GROUP","CASE"))
    action.add_argument("--explain",nargs=2,metavar=("GROUP","CASE"),help="reveal archived per-request outcomes for the primary pair")
    p.add_argument("--first",nargs=2,type=int,metavar=("SLACK_NS","SCORE"))
    a=p.parse_args(argv)
    if a.first and not a.decide:p.error("--first requires --decide")
    if a.explain:
        result=explain(a.root,*a.explain)
    elif a.decide:
        panel,key=a.decide
        z=json.loads((a.root/"budget-menu.json").read_bytes())[panel]
        row=None if a.first is None else dict(slack=a.first[0],score=a.first[1])
        result=decide(z,key,row)
    else:
        result=run(a.root)
    print(json.dumps(result))
    return 0

if __name__=="__main__":raise SystemExit(cli(__import__("sys").argv[1:]))
