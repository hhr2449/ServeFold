"""Explain a pair of equal-budget topologies from their completed native traces."""
from collections import defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
from pdcompare23 import _ints, _queue, _rank, _require, _arm_files, _digest


def _read(path):
    return json.loads(path.read_bytes())


def _rows(path):
    with path.open(encoding="utf8",newline="") as f:
        return list(csv.DictReader(f))


def _table(path,columns,records):
    with path.open("x",encoding="utf8",newline="") as f:
        out=csv.DictWriter(f,fieldnames=columns.split())
        out.writeheader()
        out.writerows(records)


def _offered(config):
    """Input-only controls. One whole prompt per remote request at arrival."""
    w=config["wire"]
    matrix=w["paths"]["groups"]
    load=[0]*len(w["paths"]["prices"])
    end=[0]*len(load)
    peak=0
    for r in config["requests"]:
        if r["dst"]<0:continue
        g=matrix[r["src"]][r["dst"]]
        cost=w.get("setup_ns",0)+((r["p"]+15)//16)*w["ns_per_page"]
        load[g]+=cost
        end[g]=max(end[g],r["at"])+cost
        peak=max(peak,end[g]-r["at"])
    return dict(offered_ns=load,busiest_ns=max(load),backlog_ns=peak)


def _transfers(folder,config,events,requests):
    commands={x["serial"]:x for x in _ints(folder/"commands.csv") if x["kind"]==0}
    by_id={x["id"]:s for s,x in commands.items()}
    _require(len(commands)==len(by_id),"expected one PD command per cache miss")
    pair={}
    for s,c in commands.items():
        i=c["id"]
        row=requests[i]
        pair[s]=(row["p"],row["d"])
        _require(c["d"]==row["d"] and events["unlock",i]==c["end_ns"]<=events["publish",i],
                 "inconsistent PD completion or visibility")
        c.update(first_service_ns=None,shared_ns=0,queue_ns=0,other_ids=set())
    overlaps=[]
    def mark(kind,s,payer,a,b,link):
        if pair[s]==pair[payer]:return
        who=commands[payer]["id"]
        commands[s]["other_ids"].add(who)
        overlaps.append(dict(kind=kind,start_ns=a,end_ns=b,link=link,
                             serial=s,id=commands[s]["id"],other_serial=payer,other_id=who))
    def blocked(s,payer,a,b,link):
        commands[s]["queue_ns"]+=b-a
        mark("waiting",s,payer,a,b,link)
    if config["wire"].get("policy","shared")!="shared":
        _queue(folder,pair,blocked)
    windows=defaultdict(list)
    for x in _rows(folder/"slices.csv"):
        s=int(x["serial"])
        if s not in pair:continue
        a,b=int(x["start_ns"]),int(x["end_ns"])
        c=commands[s]
        if c["first_service_ns"] is None:c["first_service_ns"]=a
        if int(x["weight"])<int(x["total_weight"]):
            c["shared_ns"]+=b-a
            windows[a,b,int(x["link"])].append(s)
    for (a,b,link),serials in windows.items():
        for s in serials:
            for payer in serials:
                mark("sharing",s,payer,a,b,link)
    for c in commands.values():
        _require(c["first_service_ns"] is not None,"missing PD payment")
        c["other_ids"]=sorted(c["other_ids"])
    return {i:commands[s] for i,s in by_id.items()},sorted(overlaps,key=lambda x:x["start_ns"])


def _gates(folder,config,requests,events,commands):
    # Require an exact page balance at the admission frame. Omit ambiguous releases.
    admit=defaultdict(list)
    unlock=defaultdict(list)
    for i,x in requests.items():
        admit[x["p"],x["admit_ns"]].append(i)
        unlock[x["p"],events["unlock",i]].append(i)
    pages=[(x["p"]+15)//16 for x in config["requests"]]
    prev={}
    result={}
    for x in _rows(folder/"resources.csv"):
        if x["stage"]!="P":continue
        t,p,used=int(x["time_ns"]),int(x["worker"]),int(x["used"])
        old=prev.get(p,0)
        prev[p]=used
        start=admit.get((p,t))
        freed=unlock.get((p,t))
        if not start or not freed or len(freed)!=1:continue
        owner=freed[0]
        cmd=commands.get(owner)
        if not cmd:continue
        free=config["p"][p][0]-old
        if used!=old-cmd["pages"]+sum(pages[i] for i in start):continue
        for i in start:
            if requests[i]["arrival_ns"]<t and free<pages[i]<=free+cmd["pages"]:
                result[i]=dict(id=i,p=p,at_ns=t,need_pages=pages[i],free_before=free,used_after=used,
                               unlock_id=owner,serial=cmd["serial"],released_pages=cmd["pages"],
                               peer_ids=cmd["other_ids"])
    return result


def _trace(folder,config,slo):
    requests={x["id"]:x for x in _ints(folder/"requests.csv")}
    _require(sorted(requests)==list(range(len(config["requests"]))),"missing or cancelled requests")
    events={(x["event"],int(x["id"])):int(x["time_ns"]) for x in _rows(folder/"events.csv")
            if x["event"] in ("publish","unlock")}
    commands,contention=_transfers(folder,config,events,requests)
    gates=_gates(folder,config,requests,events,commands)
    members=defaultdict(list)
    for g in _ints(folder/"grants.csv"):
        if g["stage"]==0:members[g["batch"]].append(g["id"])
    previous={}
    preceding={}
    for b in _ints(folder/"batches.csv"):
        if b["stage"]:continue
        p=b["worker"]
        preceding[p,b["start_ns"]]=previous.get(p,(-1,""))
        previous[p]=(b["end_ns"]," ".join(map(str,members[b["batch"]])))
    for i,x in requests.items():
        r=config["requests"][i]
        _require((x["p"],x["d"],x["arrival_ns"],x["output"])==(r["src"],r["dst"],r["at"],r["d"]),
                 "request records do not match the plan")
        pub=events.get(("publish",i),-1)
        _require(pub==x["ready_ns"] and (pub==-1 if r["d"]==1 else 0<=pub<=x["decode_ns"]),"invalid publication")
        prior,workers=preceding[x["p"],x["admit_ns"]]
        x.update(prior_batch_end_ns=prior,prior_batch_ids=workers,
                 idle_before_admit_ns=x["admit_ns"]-max(prior,x["arrival_ns"]))
        ttft=x["first_ns"]-x["arrival_ns"]
        e2e=x["finish_ns"]-x["arrival_ns"]
        x.update(publish_ns=pub,unlock_ns=events["unlock",i],ttft_ns=ttft,e2e_ns=e2e,
                 ok=int(ttft<=slo["ttft_ns"] and e2e<=slo["e2e_ns"]))
    return requests,commands,contention,gates

def explain(arms,slo,ids,dest,priority=None):
    """The only varying input is the matrix partitioning P-D pairs into paths."""
    plans={}
    numbers=[]
    baseline=None
    for name,path in arms.items():
        raw=(path/"config.json").read_bytes()
        data=json.loads(raw)
        summary=_read(path/"summary.json")
        _require(summary["schema"]=="ServeFold.j2/1" and summary["status"]=="complete"
                 and summary["input_sha256"]==sha256(raw).hexdigest(),"completed native arm required")
        wire=data["wire"]
        rates=wire["paths"]["prices"]
        _require(all(price==wire["ns_per_page"] for price in rates),"physical path prices must be uniform")
        fixed=data|dict(wire=wire|dict(paths=len(rates)))
        identity=(fixed,_read(path/"receipt.json")["binary_sha256"],summary["sdk_sha256"])
        if baseline is None:baseline=identity
        _require(identity==baseline,"explanation requires identical engine, requests, routes, prices and path count")
        plans[name]=data
        numbers.append(summary)
    names=list(arms)
    _require(len(names)==2,"select two distinct complete placements")
    if priority is None:priority=names
    _require(sorted(priority)==sorted(names),"candidate labels disagree with comparison input")
    controls={n:_offered(plans[n]) for n in priority}
    def simple(key):
        best=min(c[key] for c in controls.values())
        ties=[n for n in priority if controls[n][key]==best]
        return dict(pick=ties[0],ties=ties)
    rules={k:simple(k) for k in ("busiest_ns","backlog_ns")}
    metrics={}
    trace={}
    dest.mkdir()
    packets,spans,memory=[],[],[]
    for (name,path),stats in zip(arms.items(),numbers):
        rows,commands,table,gates=_trace(path,plans[name],slo)
        trace[name]=rows
        passed=sum(r["ok"] for r in rows.values())
        metrics[name]=dict(status="complete",passed=passed,qualifies=100*passed>=slo["required_percent"]*len(rows),
                           score=[len(rows)-passed,sum(r["e2e_ns"] for r in rows.values()),stats["drain_ns"],stats["wire_bytes"]])
        for i,c in sorted(commands.items()):
            packets.append(dict(arm=name,id=i,p=rows[i]["p"],d=c["d"],serial=c["serial"],pages=c["pages"],
                            bytes=c["bytes"],queued_ns=c["queued_ns"],first_service_ns=c["first_service_ns"],
                            end_ns=c["end_ns"],publish_ns=rows[i]["publish_ns"],unlock_ns=rows[i]["unlock_ns"],
                            shared_ns=c["shared_ns"],queue_ns=c["queue_ns"],peer_ids=" ".join(map(str,c["other_ids"]))))
        spans.extend(dict(arm=name,**x) for x in table)
        memory.extend(dict(x,arm=name,peer_ids=" ".join(map(str,x["peer_ids"]))) for x in gates.values())
    physical=_rank({n:metrics[n] for n in priority})
    for rule in rules.values():
        chosen=metrics[rule["pick"]]
        rule.update(passed=chosen["passed"],qualifies=chosen["qualifies"],
                    fewer_passed=metrics[physical["pick"]]["passed"]-chosen["passed"])
    before,after=trace.values()
    _require(not ids or (len(ids)==len(before) and all(int(x["id"])==i for i,x in enumerate(ids))),
             "identity count or order mismatch")
    delta=[]
    fields=("prior_batch_end_ns prior_batch_ids idle_before_admit_ns admit_ns first_ns "
            "publish_ns unlock_ns decode_ns finish_ns ttft_ns e2e_ns ok").split()
    for i in sorted(before):
        r=before[i]
        one=dict(id=i,external_id=ids[i]["external_id"] if ids else "",
                 source_row=ids[i]["source_row"] if ids else "",p=r["p"],d=r["d"],arrival_ns=r["arrival_ns"])
        for side,items in (("before",before),("after",after)):
            one.update({side+"_"+k:items[i][k] for k in fields})
        delta.append(one)
    _table(dest/"requests.csv"," ".join(delta[0]),delta)
    _table(dest/"transfers.csv","arm id p d serial pages bytes queued_ns first_service_ns end_ns publish_ns unlock_ns shared_ns queue_ns peer_ids",packets)
    _table(dest/"contention.csv","arm kind start_ns end_ns link serial id other_serial other_id",spans)
    _table(dest/"admissions.csv","arm id p at_ns need_pages free_before released_pages used_after unlock_id serial peer_ids",memory)
    gained=[x["id"] for x in delta if x["before_ok"]<x["after_ok"]]
    lost=[x["id"] for x in delta if x["before_ok"]>x["after_ok"]]
    def first(key):
        candidates=[r for r in delta if r["before_"+key]!=r["after_"+key]]
        if not candidates:return None
        r=min(candidates,key=lambda r:(min(r["before_"+key],r["after_"+key]),r["id"]))
        return dict(id=r["id"],before=r["before_"+key],after=r["after_"+key])
    focus=min(gained+lost,default=None)
    witness=None
    if focus is not None:
        victim=delta[focus]
        admission=[m for m in memory if m["id"]==focus]
        witness=dict(request=victim,admissions=admission,
                     transfers=[c for c in packets if c["id"]==focus or
                                any(m["arm"]==c["arm"] and m["unlock_id"]==c["id"] for m in admission)])
    info=dict(before=names[0],after=names[1],paths=len(rates),input_only=controls,rules=rules,
              choices=physical,physical=metrics,recovered=gained,lost=lost,
              first_publish_change=first("publish_ns"),first_admit_change=first("admit_ns"),
              first_slo_change=witness,folder=dest.name,engine_sha256=identity[1],
              explain_sha256=sha256(Path(__file__).read_bytes()).hexdigest())
    (dest/"result.json").write_text(json.dumps(info,indent=2)+"\n",encoding="utf8")
    return info


def diagnose(folder,report,pair,out):
    cells=report["cells"]["coupled"]
    _require(type(pair) is list and len(pair)==2 and len(set(pair))==2 and
             all(n in cells and cells[n]["status"]=="complete" for n in pair),
             "select two distinct complete physical placements")
    config=_read(folder/"config.json")
    _require("evidence" in report,"comparison predates identity binding, cannot attribute archived results")
    evidence=report["evidence"]
    priority=[x["name"] for x in config["placements"] if x["name"] in pair]
    for name in pair:
        sub=cells[name]["folder"]
        _require(evidence["coupled"][name]==sub,"physical candidate folder mismatch")
        recorded=evidence["files"][sub]
        _require(recorded["config.json"]==cells[name]["plan_sha256"] and
                 _arm_files(folder/sub)==recorded,"physical candidate plan or trace mismatch")
    ids=[]
    if "input" in config:
        path=folder/"input"
        _require(_digest(path/"manifest.json")==evidence["input_manifest_sha256"],"comparison input manifest mismatch")
        manifest=_read(path/"manifest.json")
        _require(_digest(path/"ids.csv")==manifest["ids_sha256"] and
                 _digest(path/"trace.csv")==manifest["trace_sha256"],"input IDs or trace no longer match manifest")
        ids=_rows(path/"ids.csv")
    result=explain({n:folder/cells[n]["folder"] for n in pair},config["slo"],ids,out/"explain",priority)
    _require(all(cells[n]["score"]==result["physical"][n]["score"] for n in pair),
             "stored comparison scores disagree with request records")
    return result
