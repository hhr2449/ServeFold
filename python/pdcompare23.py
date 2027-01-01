"""Compare complete placements under per-pair link prices and actual path sharing."""
import csv
import json
from collections import defaultdict
from hashlib import sha256


def _require(ok,why):
    if not ok:
        raise ValueError(why)


def _digest(path):
    h=sha256()
    with path.open("rb") as f:
        for block in iter(lambda:f.read(262144),b""):
            h.update(block)
    return h.hexdigest()


def _arm_files(path):
    names=("config.json","summary.json","receipt.json","requests.csv","commands.csv","events.csv",
           "slices.csv","service.csv","resources.csv","grants.csv","batches.csv","reservations.csv")
    return {k:_digest(path/k) for k in names}


def _bind(work,cells,external):
    folders={name:x["folder"] for name,x in cells.items() if x["status"]=="complete"}
    return dict(input_manifest_sha256=_digest(work/"input"/"manifest.json") if external else None,
                coupled=folders,files={f:_arm_files(work/f) for f in sorted(set(folders.values()))})


def _ints(path):
    with path.open(encoding="ascii",newline="") as f:
        for row in csv.DictReader(f):
            yield {k:int(x) for k,x in row.items()}


def _queue(folder,pair,blocked=None):
    # Grouped PD paths exclude device packets, host and migration traffic.
    # Only nonpreemptive FIFO / page queues can wait after per-hop setup.
    past=defaultdict(list)
    first=None
    total=cross=0
    for leg in _ints(folder/"service.csv"):
        s=leg["serial"]
        if s not in pair:continue
        link=leg["link"]
        if leg["queue_ns"]:
            begin,end=leg["eligible_ns"],leg["first_service_ns"]
            charged=0
            for other in reversed(past[link]):
                if other["end_ns"]<=begin:break
                a=max(begin,other["first_service_ns"])
                b=min(end,other["end_ns"])
                charged+=b-a
                payer=other["serial"]
                if blocked:blocked(s,payer,a,b,link)
                if pair[payer]==pair[s]:continue
                cross+=b-a
                order=(a,link,s,leg["part"],leg["hop"])
                if first is None or order<first[0]:
                    first=(order,dict(start_ns=a,end_ns=b,link=link,
                        waiting=dict(serial=s,part=leg["part"],p=pair[s][0],d=pair[s][1]),
                        serving=dict(serial=payer,part=other["part"],p=pair[payer][0],d=pair[payer][1])))
            _require(charged==leg["queue_ns"],"unaccounted PD queue time")
            total+=charged
        past[link].append(leg)
    return dict(pd_queue_ns=total,cross_pair_wait_ns=cross,first_cross_wait=first and first[1])


def _overlap(folder,rows):
    # Only simultaneous paid PD slices from distinct P-D pairs count.
    pair={c["serial"]:(rows[c["id"]]["p"],c["d"]) for c in _ints(folder/"commands.csv") if c["kind"]==0}
    windows=defaultdict(dict)
    with (folder/"slices.csv").open(encoding="ascii",newline="") as f:
        for x in csv.DictReader(f):
            s=int(x["serial"])
            if s not in pair or int(x["weight"])>=int(x["total_weight"]):continue
            interval=tuple(int(x[k]) for k in ("start_ns","end_ns","link"))
            windows[interval][s]=pair[s]
    total=0
    first=None
    for (start,end,link),packets in sorted(windows.items()):
        if len(set(packets.values()))<2:continue
        total+=end-start
        if first is None:
            first=dict(start_ns=start,end_ns=end,link=link,
                       commands=[dict(serial=s,p=p,d=d) for s,(p,d) in sorted(packets.items())])
    return dict(cross_pair_ns=total,first_shared=first,**_queue(folder,pair))


def _score(folder,receipt,slo):
    if receipt["status"]=="blocked":
        return dict(status="blocked",reason=receipt["reason"]),{}
    rows={x["id"]:x for x in _ints(folder/"requests.csv")}
    ok=0
    total=0
    for r in rows.values():
        ttft=r["first_ns"]-r["arrival_ns"]
        e2e=r["finish_ns"]-r["arrival_ns"]
        good=ttft<=slo["ttft_ns"] and e2e<=slo["e2e_ns"]
        r.update(ttft_ns=ttft,e2e_ns=e2e,ok=int(good))
        ok+=int(good)
        total+=e2e
    details={k:receipt[k] for k in ("wire_bytes","drain_ns","shared_ns","reserve_wait_ns","dma_by_kind")}
    return dict(status="complete",passed=ok,count=len(rows),
                qualifies=100*ok>=slo["required_percent"]*len(rows),
                score=[len(rows)-ok,total,receipt["drain_ns"],receipt["wire_bytes"]],
                **_overlap(folder,rows),**details),rows


def _rank(cells):
    candidates=sorted((k for k,x in cells.items() if x["status"]=="complete"),key=lambda k:cells[k]["score"])
    if not candidates:
        return dict(rank=[],ties=[],pick=None,deploy=None)
    pick=candidates[0]
    ties=[k for k in candidates if cells[k]["score"]==cells[pick]["score"]]
    return dict(rank=candidates,ties=ties,pick=pick,deploy=pick if cells[pick]["qualifies"] else None)



def _materialize(spec,work,source):
    """Retain the normalized input and external identities used by every cell."""
    from ingest20 import ingest, MAX_TOKENS, PAGE
    raw=spec["input"]
    _require(not raw.keys()-{"trace","format","start","limit","speed"},"unknown J2 input field")
    _require("requests" not in spec["system"],"choose external input or inline requests")
    root=work/"input"
    ingest(source.parent/raw["trace"],root,**{k:v for k,v in raw.items() if k!="trace"})
    old=csv.field_size_limit()
    csv.field_size_limit(max(old,11*(MAX_TOKENS//PAGE)))
    try:
        with (root/"trace.csv").open(encoding="utf8",newline="") as f:
            rows=[dict(at=int(r["arrival_ns"]),p=int(r["input_length"]),d=int(r["output_length"]),
                       keys=list(map(int,r["prefix"].split()))) for r in csv.DictReader(f)]
        with (root/"ids.csv").open(encoding="utf8",newline="") as f:
            identities=list(csv.DictReader(f))
    finally:
        csv.field_size_limit(old)
    _require(rows and len(rows)==len(identities),"empty or unmatched normalized requests")
    return spec["system"]|dict(requests=rows),identities


def _routes(option,system):
    rows=system["requests"]
    if "routes" in option:
        routes=option["routes"]
        _require(len(routes)==len(rows) and all(len(pair)==2 and all(type(i) is int for i in pair) for pair in routes),
                 "one source and destination per request required")
        return routes
    p,d=len(system["p"]),len(system["d"])
    _require(p and d,"empty worker pool")
    rule=option["policy"]
    _require(rule in ("paired","stripe","head"),"unknown placement policy")
    routes=[]
    for i,x in enumerate(rows):
        target={"paired":i,"stripe":i//p,"head":(x.get("keys") or [i])[0]}[rule]
        _require(type(target) is int,"head needs integer prefix labels")
        routes.append([i%p,target%d if x["d"]>1 else -1])
    return routes


def _impact(base,actual,identities,before="independent",after="coupled"):
    different={}
    for key in ("admit_ns","first_ns","ready_ns","finish_ns","ok"):
        changes=[i for i,r in actual.items() if r[key]!=base[i][key]]
        if not changes:continue
        i=min(changes,key=lambda x:(min(base[x][key],actual[x][key]),x) if key!="ok" else (actual[x]["arrival_ns"],x))
        entry={"id":i,before:base[i][key],after:actual[i][key]}
        if identities:entry.update(external_id=identities[i]["external_id"],source_row=int(identities[i]["source_row"]))
        different[key]=dict(count=len(changes),first=entry)
    return dict(differences=different,
                lost=sorted(i for i,r in actual.items() if r["ok"]<base[i]["ok"]),
                recovered=sorted(i for i,r in actual.items() if r["ok"]>base[i]["ok"]))


def compare(spec,work,run,source):
    _require(not spec.keys()-{"schema","system","placements","slo","groups","pair_ns_per_page","input","explain"},
             "unknown comparison field")
    system,options,slo=spec["system"],spec["placements"],spec["slo"]
    identities=[]
    if "input" in spec:system,identities=_materialize(spec,work,source)
    _require(set(slo)=={"ttft_ns","e2e_ns","required_percent"} and
             all(type(x) is int and x>=0 for x in slo.values()) and 0<slo["required_percent"]<=100,
             "invalid joint SLO")
    _require(options and all(set(x)-{"groups"} in ({"name","routes"},{"name","policy"}) and type(x["name"]) is str and x["name"] for x in options)
             and len(set(x["name"] for x in options))==len(options),"unique placement names required")
    _require(not system.keys()-{"p","d","requests","wire","host_pages","cache","source"} and
             "paths" not in system["wire"],"put paths and placements at comparison level")
    _require(all(not row.keys()-{"at","p","d","keys"} for row in system["requests"]),
             "comparison expects external, uncancelled requests without routes")
    p,d=len(system["p"]),len(system["d"])
    price=system["wire"]["ns_per_page"]
    _require(type(price) is int and price>0,"comparison requires a live link")
    independent=[[i*d+j for j in range(d)] for i in range(p)]
    prices=spec.get("pair_ns_per_page",[[price]*d for _ in range(p)])
    _require(len(prices)==p and all(len(row)==d for row in prices),"one price per P-D pair required")
    isolated=dict(groups=independent,prices=[x for row in prices for x in row])
    cells={"independent":{},"coupled":{}}
    uniform=dict(groups=independent,prices=[price]*(p*d))
    repriced=isolated!=uniform
    if repriced:cells["uniform"]={}
    by_price,by_path={},{}
    completed={}
    impacts={}
    origin=["external_id","source_row","source_arrival_ns"] if identities else []
    fields=("admit_ns","first_ns","reserve_ns","ready_ns","decode_ns","finish_ns","ttft_ns","e2e_ns","ok")
    with (work/"impact.csv").open("x",encoding="utf8",newline="") as sink:
        out=csv.writer(sink)
        out.writerow(["index","id","p","d","arrival_ns"]+origin+[k+"_"+s for k in cells for s in fields])
        for index,option in enumerate(options):
            name=option["name"]
            routes=_routes(option,system)
            requests=[r|dict(src=a,dst=b) for r,(a,b) in zip(system["requests"],routes)]
            shared=option.get("groups",spec.get("groups"))
            _require(shared is not None,"specify physical path groups for every placement")
            group_ids={x for row in shared for x in row}
            paths=dict(independent=isolated,coupled=dict(groups=shared,prices=[price]*len(group_ids)))
            if repriced:paths["uniform"]=uniform
            records={}
            for key,links in paths.items():
                plan=system|dict(schema="ServeFold.j2/1",requests=requests,wire=system["wire"]|dict(paths=links))
                folder=work/f"p{index}-{key}"
                # These are the only varying inputs within a comparison.
                # A second topology for the same routes has the same isolated run.
                identity=json.dumps([routes,links],separators=(",",":"))
                if identity in completed:
                    folder,result=completed[identity]
                else:
                    cfg=folder.with_suffix(".json")
                    cfg.write_text(json.dumps(plan,indent=2)+"\n",encoding="utf8")
                    result=run(cfg,folder)
                    completed[identity]=(folder,result)
                metrics,records[key]=_score(folder,result,slo)
                cells[key][name]=dict(folder=folder.name,path_count=len(links["prices"]),
                                      plan_sha256=result["input_sha256"],**metrics)
            baseline,actual=records["independent"],records["coupled"]
            _require(baseline.keys()==actual.keys(),"comparison population mismatch")
            if actual:
                impacts[name]=_impact(baseline,actual,identities)
                if repriced:
                    bridge=records["uniform"]
                    _require(bridge.keys()==actual.keys(),"uniform population mismatch")
                    by_price[name]=_impact(baseline,bridge,identities,after="uniform")
                    by_path[name]=_impact(bridge,actual,identities,before="uniform")
            for i,r in sorted(actual.items()):
                out.writerow([index,i,r["p"],r["d"],r["arrival_ns"]]+[identities[i][k] for k in origin]+
                             [rows[i][field] for rows in records.values() for field in fields])
    choices={k:_rank(v) for k,v in cells.items()}
    physical=cells["coupled"]
    proposed=choices["independent"]["deploy"]
    selected=choices["coupled"]["deploy"]
    mid=choices["uniform"]["deploy"] if repriced else proposed
    review=dict(changed=proposed!=selected,nonuniform_prices=repriced,
                price_changed_deploy=proposed!=mid,groups_changed_deploy=mid!=selected,
                unsafe=proposed is not None and not physical[proposed]["qualifies"],
                rejected_feasible=proposed is None and selected is not None)
    if proposed is not None:
        ties=choices["independent"]["ties"]
        allowed=[k for k in ties if physical[k]["qualifies"]]
        review.update(actual_passed=physical[proposed]["passed"],actual_score=physical[proposed]["score"],
                      qualifying_ties=allowed,order_affects_slo=0<len(allowed)<len(ties))
    report=dict(status="complete" if choices["coupled"]["rank"] else "blocked",
                choices=choices,cells=cells,review=review,impact=impacts)
    if repriced:
        report["attribution"]=dict(independent_to_uniform=by_price,uniform_to_coupled=by_path)
    report["evidence"]=_bind(work,physical,bool(identities))
    return report
