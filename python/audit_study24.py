"""Verify a retained split study, its deployment decision and optional full replay."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from audit_requests24 import compare,data,equal,project,records


def digest(path):
    value=hashlib.sha256()
    with path.open("rb") as stream:
        while block:=stream.read(1<<20):
            value.update(block)
    return value.hexdigest()


def receipt(root,identity=None):
    obj=data(root,"receipt24")
    equal("receipt format",obj["schema"],"ServeFold.receipt24/1")
    if identity:
        for k in ("version","source","implementation","native","frontend"):
            equal(str(root)+" "+k,obj[k],identity[k])
    members={p.relative_to(root).as_posix():p for p in root.rglob("*")
             if p.is_file() and not p.is_symlink() and p.suffix in (".csv",".json")}
    for k in ("config.json","summary.json"):
        if k not in obj["files"]:
            raise ValueError(f"missing receipt member {root/k}")
    for name,value in obj["files"].items():
        if name not in members or digest(members[name])!=value:
            raise ValueError(f"missing or changed result {root/name}")
    return obj


def tally(folder,cfg,limit):
    rows=list(records(folder,"logical"))
    equal("logical IDs",[r["id"] for r in rows],[r["id"] for r in cfg["requests"]])
    good=0
    for i,row in enumerate(rows):
        a,t,end=[int(row[k+"_ns"]) for k in ("arrival","first","end")]
        ok=(row["result"]=="success" and 0<=a<=t<=end and
            t-a<=limit["ttft_ns"] and end-a<=limit["e2e_ns"])
        equal(f"{folder.name} row {i}",(int(row["row"]),int(row["passed"])),(i,int(ok)))
        good+=ok
    return good,dict(Counter(r["result"] for r in rows))


def evaluate(root,selection,percent,policy=None,order=None,clock=None):
    seal=receipt(root)
    plan,summary=data(root,"config"),data(root,"summary")
    vote=json.loads(selection.read_bytes())
    equal("selection schema",vote["schema"],"ServeFold.selection24/1")
    equal("selection receipt",vote["receipt_sha256"],digest(root/"receipt24.json"))
    for k in ("version","source","implementation"):
        equal("selection "+k,vote[k],seal[k])
    equal("batch plan",plan["schema"],"ServeFold.batch24/1")
    equal("plan digest",summary["config_sha256"],digest(root/"config.json"))
    base=plan["base"]
    n=len(base["requests"])
    required=(percent*n+99)//100
    equal("percent and denominator",(vote["percent"],vote["logical"],vote["need"]),(percent,n,required))
    equal("candidate order",list(summary["arms"]),[r["name"] for r in plan["candidates"]])
    equal("receipt arms",seal["arms"],{k:v["status"] for k,v in summary["arms"].items()})
    live,failed,frozen=[],[],[]
    settings={}
    limit=None
    for item in plan["candidates"]:
        name=item["name"]
        arm=root/"arms"/name
        record=summary["arms"][name]
        if "freeze_from" in item:
            frozen.append(name)
            continue
        if record["status"]=="failed":
            error=data(arm,"failure")["error"]
            equal(name+" failure",record["error"],error)
            failed.append(dict(name=name,error=error))
            continue
        equal(name+" status",record["status"],"complete")
        cfg=dict(base,**item.get("set",{}))
        equal(name+" recorded plan",cfg==data(arm,"config"),True)
        equal("deployment",cfg.get("deployment","split"),"split")
        mode=cfg.get("inflight_kv","wait")
        queue=cfg.get("d_order","ready")
        if order:
            equal(name+" D order",queue,order)
        if policy:
            equal(name+" policy",mode,policy)
        if limit is None:
            limit=cfg["slo"]
        equal(name+" limits",cfg["slo"],limit)
        child=receipt(arm,seal)
        equal(name+" receipt",seal["files"][f"arms/{name}/receipt24.json"],digest(arm/"receipt24.json"))
        for path,h in child["files"].items():
            equal(name+" "+path,seal["files"][f"arms/{name}/{path}"],h)
        stats=data(arm,"summary")
        equal(name+" summary",stats,record["summary"])
        equal(name+" workload",stats["config_sha256"],digest(arm/"config.json"))
        equal(name+" policy summary",stats.get("inflight_kv","wait"),mode)
        if "inflight_kv" in stats:
            host=cfg.get("host_pages",0 if mode=="repeat" else 1)
            route=cfg.get("route","least")
            equal(name+" host and route",(stats["host_pages"],stats["route"]),(host,route))
            settings[name]=dict(route=route,override_applied=stats["override_applied"],inflight_kv=mode,
                                host_pages=host,decode_skip=cfg.get("decode_skip","auto"))
            if "d_order" in stats:
                equal(name+" D order summary",stats["d_order"],queue)
                equal(name+" skip summary",stats["decode_skip"],settings[name]["decode_skip"])
                settings[name]["d_order"]=queue
        if clock and "wire_clock" not in stats:
            raise ValueError(f"{name}: archived build did not record the wire clock")
        if "wire_clock" in stats:
            recorded=cfg["wire"].get("clock","q24")
            equal(name+" wire clock summary",stats["wire_clock"],recorded)
            if clock:
                equal(name+" required wire clock",recorded,clock)
            settings[name]["wire_clock"]=recorded
        if mode=="repeat":
            equal(name+" repeat receipt",list(records(arm,"inflight")),
                  [dict(policy=mode,host_pages="0",merged_pages=str(stats["merged_pages"]))])
        good,outcomes=tally(arm,cfg,limit)
        equal(name+" totals",(stats["logical"],stats["passed"],stats["outcomes"]),(n,good,outcomes))
        p,d=len(cfg["p"]),len(cfg["d"])
        live.append(dict(name=name,p=p,d=d,workers=p+d,passed=good,eligible=good>=required,
                         outcomes=outcomes,drain_ns=stats["drain_ns"]))
    if settings or "settings" in vote:
        equal("selection settings",set(vote["settings"]),set(settings))
        for name,fields in settings.items():
            for key,value in fields.items():
                equal(name+" selection "+key,vote["settings"][name][key],value)
    for key,expected in (("live",live),("excluded_frozen",frozen),("failed",failed),("slo",limit)):
        equal(key,vote[key],expected)
    ranked=[(r["workers"],-r["passed"],i,r["name"]) for i,r in enumerate(live) if r["eligible"]]
    best=min(ranked)[3] if ranked else None
    state="incomplete" if failed else "selected" if best else "infeasible"
    choice=best if state=="selected" else None
    equal("selection",(vote["status"],vote["choice"],vote["best_observed"]),(state,choice,best))
    return dict(version=seal["version"],source=seal["source"],implementation=seal["implementation"],
                logical=n,need=required,passed={r["name"]:r["passed"] for r in live},failed=failed,
                status=state,choice=choice,best_observed=best)


def verify(root,selection,percent,detail=None,policy=None,order=None,clock=None):
    result=evaluate(root,selection,percent,policy,order,clock)
    if not detail:
        return result
    name=result["choice"]
    if name is None:
        raise ValueError("no selected deployment to verify")
    report=data(detail,"audit")
    full=detail/"full"
    arm=root/"arms"/name
    for k,path in (("batch",root),("original",arm),("replay",full)):
        equal(k+" binding",report[k+"_sha256"],digest(path/"receipt24.json"))
    for k in ("source","version","implementation"):
        equal("replay "+k,report[k],result[k])
    equal("complete replay",(report["arm"],report["status"],report["differences"]),(name,"matched",[]))
    receipt(full,data(root,"receipt24"))
    actual=data(full,"summary")
    equal("audit enabled",actual["audit"],True)
    equal("replay workload",actual["config_sha256"],digest(full/"config.json"))
    equal("decision replay",(report["schema"],report["freeze_from"],report["previous_observability"]),
          ("ServeFold.replay24/1",None,"requests"))
    for k in ("logical","passed","drain_ns"):
        equal("replay "+k,report[k],actual[k])
    result["independent_replay"]=compare(full,arm,project(full))
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--batch",type=Path,required=True)
    p.add_argument("--selection",type=Path,required=True)
    p.add_argument("--percent",required=True,type=int)
    p.add_argument("--policy",choices=("wait","repeat"))
    p.add_argument("--order",choices=("ready","reserve","arrival"),help="require one D queue policy in every live arm")
    p.add_argument("--clock",choices=("q24","fractional"),help="require an explicit clock receipt in every live arm")
    p.add_argument("--detail",type=Path,help="replay directory of the selected requests arm")
    a=p.parse_args()
    if not 1<=a.percent<=100:
        p.error("percent must be in 1..100")
    try:
        answer=verify(a.batch,a.selection,a.percent,a.detail,a.policy,a.order,a.clock)
    except (ValueError,KeyError,FileNotFoundError) as exc:
        p.error(str(exc))
    print(json.dumps(answer,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()

