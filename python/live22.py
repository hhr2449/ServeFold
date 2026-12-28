"""Event-driven PP admission, feedback and replicated expert routing for cluster22."""
from collections import defaultdict
from fractions import Fraction
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess

def need(ok,why):
    if not ok:
        raise ValueError(why)

def write(path,data):
    with path.open("x",encoding="utf8") as f:
        json.dump(data,f,indent=2)
        f.write("\n")

def encode(spec,arm,requests,file):
    routes=arm["experts"]
    action=arm.get("override")
    override=[-1,0,0]
    if action is not None:
        j=action["dispatch_id"]
        need(0<=j<len(requests) and requests[j][:2]==[action["id"],action["attempt"]],"unbound intervention")
        override=[j,action["step"],action["actual"]]
    with file.open("x") as f:
        print(len(requests),arm.get("width",spec["width"]),spec["chunk"],arm["credit"],arm.get("pages",spec["pages"]),len(routes),
              {"gate":0,"live":1,"g05":2,"price":3}[arm["policy"]],*override,int(spec["detail"]),file=f)
        need(len(arm["stages"])==2,"two PP prices required")
        for block in [arm["stages"],*routes]:
            for price in block:
                need(len(price)==3 and all(type(x) is int and x>=0 for x in price),"invalid service price")
                print(*price,file=f)
        need(all(len(x)==3 for x in routes),"need forward/compute/return")
        for row in requests:
            print(*row[:6],row[6]%len(routes) if routes else 0,file=f)

def metrics(folder,requests,sla,rate):
    with (folder/"jobs.csv").open() as f:
        rows=list(csv.DictReader(f))
    with (folder/"stats.csv").open() as f:
        stats,=[{k:int(v) for k,v in r.items()} for r in csv.DictReader(f)]
    need(len(rows)==len(requests),"missing live job")
    tenants=defaultdict(list)
    for j,(r,given) in enumerate(zip(rows,requests)):
        need([int(r[k]) for k in ("dispatch_id","id","attempt","arrival_ns","tenant","prompt","output")]==[j,*given[:6]],
             "job identity mismatch")
        tenants[given[3]].append((int(r["first_ns"])-given[2],int(r["finish_ns"])-given[2]))
    detail={}
    for tenant,pairs in tenants.items():
        first,end=map(sorted,zip(*pairs))
        n=len(pairs)
        p=(95*n-1)//100
        detail[str(tenant)]=dict(n=n,first95=first[p],end95=end[p],
            first_met=sum(t<=sla["first_ns"] for t in first),end_met=sum(t<=sla["end_ns"] for t in end))
    shares=[Fraction(100*x["first_met"],x["n"]) for x in detail.values()]
    gap=max(shares)-min(shares)
    cost=stats["drain_ns"]*rate
    failed=[k for k,r in detail.items() if 100*min(r["first_met"],r["end_met"])<95*r["n"]]
    excess=max(0,cost-sla["budget"])
    unfair=gap>Fraction(str(sla["gap_pct"]))
    return dict(stats=stats,tenants=detail,gap_pct=float(gap),cost=cost,failed_tenants=failed,
                unfair=unfair,excess=excess,eligible=not (failed or unfair or excess))

def execute(raw,plan,out,binary):
    from decimal import Decimal
    spec=json.loads(raw,parse_float=Decimal)
    need(all(type(spec["sla"][k]) is int and spec["sla"][k]>=0 for k in ("first_ns","end_ns","budget")),
         "SLA times and budget require nonnegative integers")
    requests=spec["arrivals"]
    need(requests and all(len(r)==7 and all(type(x) is int for x in r) and r[6]>=0 for r in requests),
         "expected id, attempt, arrival_ns, tenant, prompt, output, gate")
    need(len(set(tuple(r[:2]) for r in requests))==len(requests),"duplicate attempt")
    arms=spec["arms"]
    need(spec["calendar"] in ("auto","heap","scan","chain","fold"),"unknown live calendar")
    keys=[a["name"] for a in arms]
    need(keys and len(keys)==len(set(keys)) and all(re.fullmatch("[a-z][a-z_0-9]*",k) for k in keys),"layout names")
    need(not out.exists(),"new output required")
    temp=out.with_name(out.name+".building")
    temp.mkdir()
    (temp/"plan.json").write_bytes(raw)
    digest=sha256(binary.read_bytes()).hexdigest()
    plugin=binary.parent/"residual.dll"
    routed=any(a["policy"]=="g05" for a in arms)
    if routed:
        route_digest=sha256(plugin.read_bytes()).hexdigest()
    results={}
    for arm in arms:
        key=arm["name"]
        need(type(arm["rate"]) is int and arm["rate"]>=0,"invalid rental rate")
        encode(spec,arm,requests,temp/(key+".live"))
        pressure=arm.get("pressure","wait")
        need(pressure in ("wait","restart"),"unknown pressure policy")
        calendar=spec["calendar"]+("+restart" if pressure=="restart" else "")
        args=[str(binary),"--live",key+".live",key,calendar]
        if "resident" in arm:
            args.extend(["--resident",str(arm["resident"])])
        proc=subprocess.run(args,cwd=temp,text=True,capture_output=True)
        write(temp/(key+".receipt.json"),dict(argv=args,code=proc.returncode,stderr=proc.stderr))
        proc.check_returncode()
        results[key]=dict(intervention="override" in arm,pressure=pressure,**metrics(temp/key,requests,spec["sla"],arm["rate"]))
    eligible=sorted((v["cost"],v["stats"]["drain_ns"],k) for k,v in results.items() if v["eligible"] and not v["intervention"])
    best=[k for c,t,k in eligible if (c,t)==eligible[0][:2]]
    need(sha256(binary.read_bytes()).hexdigest()==digest,"binary changed")
    result=dict(schema=spec["schema"],units="ns",source=spec["source"],input_sha256=sha256(raw).hexdigest(),
        binary_sha256=digest,sdk_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),arms=results,
        decision="infeasible" if not best else "tie" if len(best)>1 else "winner",
        selected=best[0] if len(best)==1 else None,best=best)
    if routed:
        need(sha256(plugin.read_bytes()).hexdigest()==route_digest,"router changed")
        result["router_sha256"]=route_digest
    write(temp/"summary.json",result)
    temp.rename(out)
    return result
