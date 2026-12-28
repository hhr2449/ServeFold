"""Lock policy and capacity choices before replaying later independent arrival windows."""
import csv
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from api18 import load
from ingest20 import ingest
from study20 import atomic_json, study
from windows20 import thresholds, _windows
from workload import digest
from rescore22 import checks, recompute


def read(path):
    with path.open(encoding="utf-8",newline="") as f:
        yield from csv.DictReader(f)


def declare(spec,base):
    options={"kind","trace","format","windows","replicas","common","slo","cases","intervention","seed","reviews"}
    if spec.keys()-options:
        raise ValueError("unknown transfer option")
    spans=spec["windows"]
    last=0
    if len(spans)<2:
        raise ValueError("need a development and at least one later window")
    for w in spans:
        if (set(w)!={"start","limit"} or any(type(x) is not int for x in w.values()) or
                w["start"]<last or w["limit"]<=0):
            raise ValueError("provide ordered non-overlapping start and limit pairs")
        last=w["start"]+w["limit"]
    counts=spec["replicas"]
    if not counts or any(type(m) is not int or m<1 for m in counts) or len(counts)!=len(set(counts)):
        raise ValueError("expected distinct positive replica counts")
    common=dict(spec["common"])
    if {"interaction","lifecycle","first_send_ns","slo","policy","trace","route","out","seed","parameters","views"}&common.keys() or "instances" in common["pool"]:
        raise ValueError("use a static pool, per-window origin, and top-level slo and replicas")
    if isinstance(common.get("model"),dict):
        if set(common["model"])!={"profile"}:
            raise ValueError("expected a profile file")
        common["model"]={"profile":str((base/common["model"]["profile"]).resolve())}
    cases=[dict(c) for c in spec["cases"]]
    for item in cases:
        if "policy" in item:item["policy"]=str((base/item["policy"]).resolve())
    if set(spec["slo"])!={"ttft_ms","e2e_ms","required_percent"}:
        raise ValueError("transfer slo requires exactly ttft_ms, e2e_ms and required_percent")
    band=dict(spec["slo"],name="service")
    thresholds({"bands":[band]})
    price=Fraction(str(common.get("gpu_hour_cost",1)))
    if price<=0:
        raise ValueError("cost ranking requires a positive price shared by all candidates")
    if "reviews" in spec:
        checks(spec["reviews"],price)
    if "intervention" in spec:
        check_point(spec["intervention"],spans,counts,cases)
    return common,cases,band,price


def window_name(i):
    return f"w{i}" if type(i) is int else i


def check_point(point,spans,counts,cases):
    if not isinstance(point,dict):
        raise ValueError("intervention requires an object")
    fields={"replicas","case","window","scope","id","external_id","source_row","instance","first_visible"}
    if point.keys()-fields:
        raise ValueError("unknown intervention option")
    if ("window" in point)==("scope" in point):
        raise ValueError('specify one intervention.window or explicitly use scope="each_window"')
    if "scope" in point:
        if point["scope"]!="each_window" or {"source_row","external_id"}&point.keys():
            raise ValueError("each_window selects a local position or first visible request independently")
        limits=[w["limit"] for w in spans]
    else:
        names=[f"w{i}" for i in range(len(spans))]
        name=window_name(point["window"])
        if name not in names:
            raise ValueError("intervention.window is outside the configured windows")
        limits=[spans[names.index(name)]["limit"]]
    m=point["replicas"]
    if type(m) is not int or m<2 or m not in counts or point["case"] not in [c["name"] for c in cases]:
        raise ValueError("intervention requires an existing case and at least two replicas in the grid")
    ids=point.keys()&{"id","source_row","external_id"}
    if "first_visible" in point:
        if point["first_visible"] is not True or ids or "instance" in point:
            raise ValueError("first_visible=true cannot be combined with an explicit request or instance")
        return
    if not ids or type(point.get("instance")) is not int or not 0<=point["instance"]<m:
        raise ValueError("select a request with an alternate instance")
    if "id" in point and (type(point["id"]) is not int or not 0<=point["id"]<min(limits)):
        raise ValueError("id must be a local position in each selected window")
    if "source_row" in point and (type(point["source_row"]) is not int or point["source_row"]<0):
        raise ValueError("source_row must be a nonnegative integer")
    if "external_id" in point and (type(point["external_id"]) is not str or not point["external_id"]):
        raise ValueError("external_id must be a nonempty string matching ids.csv")


def resolve_point(point,name,inputs):
    if point is None or ("window" in point and window_name(point["window"])!=name):
        return None
    if "first_visible" in point:
        return dict(case=point["case"],first_visible=True)
    fields=point.keys()&{"id","external_id","source_row"}
    matched=[int(row["id"]) for row in read(inputs/"ids.csv")
             if all(row[k]==str(point[k]) for k in fields)]
    if len(matched)!=1:
        raise ValueError(f"{name}: request identity does not uniquely match ids.csv")
    return dict(case=point["case"],id=matched[0],instance=point["instance"])


def source_window(source,sha,fmt,span,folder):
    if not folder.exists():
        ingest(source,folder,format=fmt,**span)
    meta=load(folder/"manifest.json")
    if (meta["source_sha256"]!=sha or meta["format"]!=fmt or meta["start"]!=span["start"]
            or meta["requests"]!=span["limit"] or digest(folder/"ids.csv")!=meta["ids_sha256"]
            or digest(folder/"trace.csv")!=meta["trace_sha256"]):
        raise ValueError("input window has changed")
    return meta


def impact(folder,status,inputs,point,meta):
    if status["status"]!="complete":return status
    changed=folder/"control/alternate-diff"
    dispatch=load(changed/"comparison.json")
    original=folder/"cells"/status["case"]
    if digest(original/"events.csv")!=digest(folder/"control/same/events.csv"):
        raise ValueError("identity intervention changed resource events")
    records={int(r["id"]):r for r in read(inputs/"ids.csv")}
    index={i:r["external_id"] for i,r in records.items()}
    target=records[status["id"]]
    if (dispatch["intervention"]["id"]!=status["id"] or
            int(target["source_row"])!=meta["start"]+status["id"] or
            digest(inputs/"ids.csv")!=meta["ids_sha256"]):
        raise ValueError("intervention target differs from the imported identity")
    identity=dict(scope=point.get("scope","single"),window=inputs.parent.name,case=status["case"],
                  replicas=point["replicas"],id=status["id"],external_id=target["external_id"],
                  source_row=int(target["source_row"]),source_arrival_ns=int(target["source_arrival_ns"]),
                  ids_sha256=meta["ids_sha256"],source_sha256=meta["source_sha256"])
    affected=0
    swapped={"new_miss":[],"recovered":[]}
    for row in read(changed/"impact.csv"):
        if row["effect"]!="unchanged":affected+=1
        if row["crossing"] in swapped:
            swapped[row["crossing"]].append(index[int(row["id"])])
    return dict(status="complete",id=status["id"],external_id=index[status["id"]],target=identity,
                affected=affected,**swapped,point=dispatch["intervention"],
                events=dispatch["event_comparison"],first_change=dispatch["first_dispatch_change"])


def outcome(path,name,band):
    m=load(path/"metrics.json")
    (a,b,pct),=thresholds({"bands":[band]}).values()
    first=end=rows=joint=0
    for row in read(path/"requests.csv"):
        sent=int(row["send"])
        early=int(row["first"])-sent<=a
        late=int(row["finish"])-sent<=b
        first+=early
        end+=late
        joint+=early and late
        rows+=1
    needed=(rows*pct+99)//100
    if rows!=m["requests"] or joint!=m["slo_good"] or (joint>=needed)!=m["feasible"]:
        raise ValueError("independent SLO count differs from online execution")
    return dict(candidate=name,requests=rows,needed=needed,good=joint,ttft_good=first,e2e_good=end,
                feasible=joint>=needed,separate=min(first,end)>=needed,gpu_ns=m["gpu_ns"],
                p90_e2e_ns=m["p90_e2e_ns"])


def select(rows,order,gate="feasible"):
    allowed=[r for r in rows if r[gate]]
    score=lambda row:tuple(row[k] for k in order)
    best=min(map(score,allowed),default=None)
    ties=[r["candidate"] for r in allowed if score(r)==best]
    return dict(selected=ties[0] if ties else None,ties=ties)


COST=("gpu_ns","p90_e2e_ns")
LATENCY=COST[::-1]


def decide(rows):
    return dict(cost=select(rows,COST),latency=select(rows,LATENCY),separate=select(rows,COST,"separate"))


def transfer_loss(locked,rows,price):
    cells={r["candidate"]:r for r in rows}
    cheapest=cells.get(select(rows,COST)["selected"])
    scores={}
    for key,decision in locked.items():
        name=decision["selected"]
        choice=cells.get(name)
        if choice is None:
            state="miss" if cheapest else "both_infeasible"
        else:
            state="pass" if choice["feasible"] else "unsafe"
        extra=choice["gpu_ns"]-cheapest["gpu_ns"] if state=="pass" else None
        scores[key]=dict(candidate=name,state=state,good=choice["good"] if choice else None,
                         gpu_ns=choice["gpu_ns"] if choice else None,extra_gpu_ns=extra,
                         extra_cost=str(price*extra/3600000000000) if extra is not None else None)
    return scores


def run(spec,base,source,sha,out,max_new):
    common,cases,band,price=declare(spec,base)
    point=spec.get("intervention")
    given=dict(band)
    pct=given.pop("required_percent")
    given.pop("name")
    common["slo"]=dict(given,min_rate=f"{pct}/100")
    grid=[]
    populations={}
    documents=[]
    reports=[]
    used=0
    lock=out/"development.json"
    total=len(spec["windows"])*len(spec["replicas"])*len(cases)
    for i,span in enumerate(spec["windows"]):
        name=f'w{i}'
        inputs=out/name/"input"
        meta=source_window(source,sha,spec["format"],span,inputs)
        populations[name]={k:meta[k] for k in ("source_sha256","start","requests","trace_sha256","ids_sha256")}
        rule=resolve_point(point,name,inputs)
        documents.extend(inputs/f for f in ("manifest.json","ids.csv","trace.csv"))
        rows=[]
        event=None
        for m in spec["replicas"]:
            settings=dict(common,pool=dict(common["pool"],instances=m))
            study_spec=dict(common=settings,cases=cases,seed=spec.get("seed",0))
            if rule and point["replicas"]==m:
                study_spec.update(events=True,intervention=rule)
            path=out/name/f"m{m}"
            job=study(study_spec,path,trace=inputs/"trace.csv",resume=path.exists(),max_new=max_new)
            used+=job["evaluated"]
            documents.extend(path/f for f in ("study.json","surface.csv","manifest.json"))
            if max_new is not None:
                max_new-=job["new_cells"]
            if job["status"]!="complete":
                return dict(status="partial",evaluated=used,total=total),documents
            for case in cases:
                cell=path/"cells"/case["name"]
                rows.append(outcome(cell,f'{m}/{case["name"]}',band))
                documents.extend(cell/f for f in ("metrics.json","requests.csv","decisions.csv","complete.json"))
            if job["intervention"]:
                event=impact(path,job["intervention"],inputs,point,meta)
                if event["status"]=="complete":
                    for ctrl in ("same","alternate"):
                        documents.extend(path/"control"/(ctrl+"-diff")/f for f in ("comparison.json","impact.csv"))
                        documents.extend(path/"control"/ctrl/f for f in ("requests.csv","decisions.csv","events.csv"))
                    documents.append(path/"cells"/point["case"]/"events.csv")
            grid.append(dict(window=name,study=str(path)))
            if max_new==0 and m!=spec["replicas"][-1]:
                return dict(status="partial",evaluated=used,total=total),documents
        winners=decide(rows)
        if i==0:
            frozen=dict(trace_sha256=meta["trace_sha256"],source_sha256=sha,rows=rows,choices=winners)
            if lock.exists() and load(lock)!=frozen:
                raise ValueError("locked development choices differ")
            if not lock.exists():atomic_json(lock,frozen)
            locked=load(lock)["choices"]
            documents.append(lock)
        reports.append(dict(window=name,start=span["start"],requests=span["limit"],rows=rows,
                            optimum=winners,transfer=transfer_loss(locked,rows,price),impact=event))
        if max_new==0 and used<total:
            return dict(status="partial",evaluated=used,total=total),documents
    # Independent multi-window accounting validates the per-study manifests.
    path=out/"cross"
    if path.exists():
        raise ValueError("transfer comparison already committed")
    with TemporaryDirectory(dir=out) as scratch:
        ready=Path(scratch)/"cross"
        summary=_windows(dict(studies=grid,bands=[band],gpu_hour_prices=[str(price)]),ready,populations)
        ready.rename(path)
    consolidations={r["candidate"]:r for r in read(path/"candidates.csv")}
    stable=[]
    for cell in reports[0]["rows"]:
        key=cell["candidate"]
        cmp=consolidations[key]
        stable.append(dict(candidate=key,gpu_ns=int(cmp["gpu_ns"]),p90_e2e_ns=int(cmp["worst_e2e_ns"]),
                           feasible=cmp["feasible"]=="True"))
    documents.extend(path/f for f in ("config.json","cells.csv","costs.csv","candidates.csv","windows.json"))
    result=dict(status="complete",total=total,source_sha256=sha,price=str(price),development=locked,
                slo=band,intervention=point,
                targets=[w["impact"]["target"] for w in reports if w["impact"] and w["impact"]["status"]=="complete"],
                windows=reports,all_windows_cost=select(stable,COST),all_windows_latency=select(stable,LATENCY),
                reversals=summary["reversals"])
    if "reviews" in spec:
        members={str(f.relative_to(out)) for f in documents}
        result["reviews"]=recompute(out,result,spec["reviews"],members)
        atomic_json(out/"reviews.json",result["reviews"])
        documents.append(out/"reviews.json")
    return result,documents
