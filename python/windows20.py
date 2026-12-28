"""Compare complete online studies at multiple replica counts and independent windows."""
import argparse
from collections import defaultdict
from contextlib import ExitStack
import csv
from fractions import Fraction
from itertools import combinations
import json
from pathlib import Path

from api18 import load, save
from ranks20 import Ranks
from study20 import checked, signature
from workload import digest, integer_ns


def csv_table(path,rows):
    with path.open("x", newline="") as f:
        w=csv.DictWriter(f,fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)


def thresholds(config):
    bands = {}
    for row in config["bands"]:
        name = row["name"]
        if not isinstance(name,str) or not name or name in bands:
            raise ValueError("provide distinct SLO band names")
        if row.keys()!={"name","ttft_ms","e2e_ms","required_percent"}:
            raise ValueError("expected name, ttft_ms, e2e_ms, required_percent for each band")
        percent = row["required_percent"]
        if type(percent) is not int or not 1<=percent<=100:
            raise ValueError("required_percent must be an integer from 1 to 100")
        bands[name]=(integer_ns(str(row["ttft_ms"]),6),integer_ns(str(row["e2e_ms"]),6),percent)
    if not bands:
        raise ValueError("at least one SLO band is required")
    return bands


def cross(path, bands, scratch):
    # Misses on TTFT occupy ranks above every possible E2E. This keeps the full denominator.
    impossible=1<<63
    analysis=path.parent/"analysis.json"
    domain=load(analysis).get("length_domain") if analysis.is_file() else None
    mask=None
    if domain:
        bits=path.parent/"outside2048.bits"
        if digest(bits)!=domain["mask_sha256"]:
            raise ValueError(f"{bits}: length mask differs from the recorded analysis")
        mask=bits.read_bytes()
    with ExitStack() as files, path.open(newline="") as stream:
        ranks={label:Ranks(files,scratch) for label in bands}
        good=dict.fromkeys(bands,0)
        first=dict.fromkeys(bands,0)
        final=dict.fromkeys(bands,0)
        outside_good=dict.fromkeys(bands,0)
        for row in csv.DictReader(stream):
            start=int(row["send"])
            ttft=int(row["first"])-start
            e2e=int(row["finish"])-start
            if mask is not None:
                i=int(row["id"])
                outside=(mask[i//8]>>(i%8))&1
            for label,(early,late,_) in bands.items():
                first[label]+=ttft<=early
                final[label]+=e2e<=late
                if ttft<=early and e2e<=late:
                    good[label]+=1
                    if mask is not None:
                        outside_good[label]+=outside
                ranks[label].append(e2e if ttft<=early else impossible)
        for label,(early,late,pct) in bands.items():
            n=ranks[label].count
            if not n:
                raise ValueError(f"empty input at {path}")
            required=(pct*n+99)//100
            edge=ranks[label].nearest([pct])[pct]
            inside=needed_outside=None
            sensitivity="unknown"
            if domain:
                inside=good[label]-outside_good[label]
                needed_outside=max(0,required-inside)
                sensitivity=("pass" if needed_outside==0 else "fail" if needed_outside>domain["outside"]
                             else "depends")
            yield dict(band=label,ttft_ns=early,e2e_ns=late,requests=n,good=good[label],
                       needed=required,good_margin=good[label]-required,feasible=good[label]>=required,
                       ttft_good=first[label],e2e_good=final[label],both_missed=n-first[label]-final[label]+good[label],
                       separate_pass=min(first[label],final[label])>=required,
                       length_limit=domain["limit"] if domain else None,outside=domain["outside"] if domain else None,
                       inside_good=inside,outside_good=outside_good[label] if domain else None,
                       needed_outside=needed_outside,if_inside_fixed=sensitivity,
                       min_e2e_ns=None if edge==impossible else edge,
                       e2e_margin_ns=None if edge==impossible else late-edge)


def plan_shape(plan):
    cfg=plan["config"]
    common=dict(cfg["common"])
    if "lifecycle" in common or "interaction" in common:
        raise ValueError("use independent static replica studies with external arrivals")
    pool=dict(common.pop("pool"))
    m=pool.pop("instances")
    if type(m) is not int or m < 1:
        raise ValueError("each study must use a positive homogeneous instance count")
    common.pop("slo",None)
    common.pop("gpu_hour_cost",None)
    if "first_send_ns" in common:
        common["first_send_ns"]="explicit per window"
    # Compare actual hashes for external profile and policy files, allowing their paths to differ.
    if isinstance(common.get("model"),dict):
        common["model"]="external profile"
    policies=[{k:v for k,v in item.items() if k!="policy"} for item in cfg["cases"]]
    fingerprint=signature([common,pool,policies,cfg.get("seed",0),plan["software"],
                           plan["external"],plan["policy_sha256"],plan["page_size"]])
    return fingerprint,m


def read_studies(cfg,base):
    expected=None
    workloads={}
    origins={}
    data={}
    for item in cfg["studies"]:
        if item.keys()!={"window","study"}:
            raise ValueError("each entry requires a window name and study directory")
        window=item["window"]
        if not isinstance(window,str) or not window:
            raise ValueError("window must be a nonempty string")
        location=(base/item["study"]).resolve()
        plan=load(location/"manifest.json")
        status=load(location/"study.json")
        if status["status"]!="complete" or status["fingerprint"]!=signature(plan):
            raise ValueError(f"{location}: incomplete or changed study")
        shape,m=plan_shape(plan)
        if expected is None:
            expected=shape
        if expected!=shape:
            raise ValueError(f"{window}: pool, software, clock or policy contract differs")
        if workloads.setdefault(window,plan["trace_sha256"])!=plan["trace_sha256"]:
            raise ValueError(f"{window}: workloads differ across replica counts")
        origin=plan["config"]["common"].get("first_send_ns")
        if origins.setdefault(window,origin)!=origin:
            raise ValueError(f"{window}: first_send_ns differs across replica counts")
        for case in plan["config"]["cases"]:
            name=case["name"]
            p=location/"cells"/name
            if not checked(p,signature([plan,name,None])):
                raise ValueError(f"{p}: missing completion record")
            key=m,name
            cells=data.setdefault(key,{})
            if window in cells:
                raise ValueError(f"duplicate study for {window}, {key}")
            cells[window]=(p,load(p/"metrics.json"))
    if len(workloads)<2:
        raise ValueError("two or more independent windows required")
    return expected,workloads,data,origins


def ranking_protocol(config,data):
    # Study directories may be relocated. Keep the window and tie-breaking order.
    return signature([config["bands"],config.get("gpu_hour_prices",[1]),
                      [[m,case,list(cells)] for (m,case),cells in data.items()]])


def rank(summary,band):
    rows=[r for r in summary if r["band"]==band]
    def scores(r):
        return r["replicas"],r["worst_ttft_ns"],r["worst_e2e_ns"]
    for r in rows:
        own=scores(r)
        r["pareto"]=not any(scores(s)!=own and all(x<=y for x,y in zip(scores(s),own)) for s in rows)
    eligible=[r for r in rows if r["feasible"]]
    def winners(keys):
        best=min((tuple(x[k] for k in keys) for x in eligible),default=None)
        return [x["candidate"] for x in eligible if tuple(x[k] for k in keys)==best]
    ties=winners(("replicas","worst_e2e_ns"))
    return dict(eligible=len(eligible),decision="optimal" if ties else "infeasible",
                selected=ties[0] if ties else None, ties=ties,least_gpu_time=winners(("gpu_ns",)),
                pareto=[r["candidate"] for r in rows if r["pareto"]])


def reversals(data,windows):
    found=[]
    for (m,name),(other,peer) in combinations(data,2):
        if other!=m:
            continue
        for a,b in combinations(windows,2):
            def diff(w):
                return data[m,name][w][1]["p90_e2e_ns"]-data[m,peer][w][1]["p90_e2e_ns"]
            x,y=diff(a),diff(b)
            if x*y<0:
                found.append(dict(replicas=m,left=name,right=peer,window1=a,window2=b,
                                  left_minus_right_ns=[x,y]))
    return found


def windows(config,out):
    """Rescore independent static pools, separating fully comparable and missing candidates."""
    return _windows(config,out,None)


def _windows(config,out,populations):
    base=Path.cwd()
    if isinstance(config,(str,Path)):
        path=Path(config).resolve()
        base,config=path.parent,load(path)
    if config.keys()-{"studies","bands","gpu_hour_prices"}:
        raise ValueError("unknown multi-window field")
    bands=thresholds(config)
    prices=[Fraction(str(x)) for x in config.get("gpu_hour_prices",[1])]
    if not prices or any(x<0 for x in prices):
        raise ValueError("provide nonnegative scenario prices per GPU hour")
    contract,workloads,data,origins=read_studies(config,base)
    # Only transfer has verified original IDs and disjoint source rows before normalization.
    if populations is None:
        if len(set(workloads.values()))!=len(workloads):
            raise ValueError("identical workloads must use the same window name")
    else:
        if workloads!={w:p["trace_sha256"] for w,p in populations.items()}:
            raise ValueError("study does not match the imported window")
        if len({p["ids_sha256"] for p in populations.values()})!=len(workloads):
            raise ValueError("repeated source population")
    out=Path(out).resolve()
    out.mkdir(parents=True)
    complete,missing,details,summary,costs={},{},[],[],[]
    for (m,name),cells in data.items():
        label=f"{m}/{name}"
        absent=[w for w in workloads if w not in cells]
        if absent:
            missing[label]=absent
            continue
        complete[m,name]=cells
        groups=defaultdict(list)
        for w,(folder,metrics) in cells.items():
            for outcome in cross(folder/"requests.csv",bands,out):
                if metrics["requests"]!=outcome["requests"]:
                    raise ValueError(f"{w}/{label}: request count mismatch")
                r=dict(window=w,candidate=label,replicas=m,case=name,**outcome,
                       p90_ttft_ns=metrics["p90_ttft_ns"],p90_e2e_ns=metrics["p90_e2e_ns"],
                       gpu_ns=metrics["gpu_ns"],hit_tokens=metrics["hit_tokens"],preempt=metrics["preempt"])
                details.append(r)
                groups[r["band"]].append(r)
        allocated=sum(v[1]["gpu_ns"] for v in cells.values())
        for p in prices:
            costs.append(dict(candidate=label,gpu_ns=allocated,price_per_gpu_hour=float(p),
                              cost=float(allocated*p/3600000000000)))
        for band,rows in groups.items():
            worst=max(rows,key=lambda r:r["p90_e2e_ns"])
            breaks=[r["window"] for r in rows if not r["feasible"]]
            separate_only=[r["window"] for r in rows if r["separate_pass"] and not r["feasible"]]
            sensitive=[r["window"] for r in rows if r["if_inside_fixed"]=="depends"]
            edges=[r["min_e2e_ns"] for r in rows]
            summary.append(dict(band=band,candidate=label,replicas=m,case=name,feasible=not breaks,
                                separate_only_windows=json.dumps(separate_only),
                                length_sensitive_windows=json.dumps(sensitive),
                                failing_windows=json.dumps(breaks),worst_window=worst["window"],
                                worst_e2e_ns=worst["p90_e2e_ns"],worst_ttft_ns=max(r["p90_ttft_ns"] for r in rows),
                                min_e2e_ns=None if None in edges else max(edges),gpu_ns=allocated))
    if not complete:
        raise ValueError("no candidates cover every window")
    decisions={k:rank(summary,k) for k in bands}
    result=dict(contract=contract,ranking_protocol=ranking_protocol(config,data),
                workloads=workloads,decisions=decisions,
                omitted_incomplete_candidates=missing,reversals=reversals(complete,workloads),
                length_sensitivity="Hold results inside the profile length limit fixed. Interference with outside "
                                   "requests may also change those results. Unknown without a recorded length mask.",
                scope="Independent cold runs. No hardware accuracy inferred outside measured cases.",
                objective="feasible in every window, then replicas, worst p90 E2E, input order")
    if populations is not None:
        result["populations"]=populations
    if any(t is not None for t in origins.values()):
        result["first_send_ns"]=origins
    csv_table(out/"cells.csv",details)
    csv_table(out/"candidates.csv",summary)
    csv_table(out/"costs.csv",costs)
    save(out/"windows.json",result)
    save(out/"config.json",dict(config,studies=[
        dict(row,study=str((base/row["study"]).resolve())) for row in config["studies"]]))
    return result


def cli(argv):
    p=argparse.ArgumentParser(prog="servefold windows",description=__doc__)
    p.add_argument("--config",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    try:
        r=windows(**vars(p.parse_args(argv)))
        print(json.dumps(r["decisions"]))
    except (ValueError,KeyError,TypeError,OSError,ZeroDivisionError) as err:
        p.error(str(err))
