"""Compose online PP engines over a common device and network service."""
import csv,json,re,subprocess
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

if __package__:
    from .live22 import need,metrics,write
else:
    from live22 import need,metrics,write


def fields(data,allowed):
    extra=data.keys()-set(allowed.split())
    need(not extra,f"unsupported pool fields {sorted(extra)}")


def emit(spec,arm,path):
    fields(arm,"name service deploy override routing")
    models,cards,links=spec["models"],spec["cards"],spec["links"]
    occupants=set()
    leased=set()
    quotas=[0]*len(cards)
    service=arm["service"]
    need(service in ("shared","fifo","private"),"choose shared, fifo or private")
    private=service=="private"
    for c in cards:
        fields(c,"kind pages rate")
        need(type(c["pages"]) is int and type(c["rate"]) is int and min(c["rate"],c["pages"])>=0,"invalid card")
    for a,b,f,g in links:
        need(all(type(x) is int for x in (a,b,f,g)) and f>=0 and g>=1,"invalid link")
    need(len(arm["deploy"])==len(models)>0,"one deployment per model")
    target=[-1,0,0,0]
    if "override" in arm:
        x=arm["override"]
        fields(x,"model dispatch_id id attempt step actual")
        m,j=x["model"],x["dispatch_id"]
        need(0<=m<len(models) and 0<=j<len(models[m]["arrivals"]) and
             models[m]["arrivals"][j][:2]==[x["id"],x["attempt"]],"unbound intervention")
        target=[m,j,x["step"],x["actual"]]

    body=[]
    rules=any("urgency" in d for d in arm["deploy"])
    def put(*values):
        need(all(type(x) is int for x in values),"expected integer configuration")
        body.append(" ".join(map(str,values)))
    for m,(model,d) in enumerate(zip(models,arm["deploy"])):
        fields(model,"name arrivals bytes weight price")
        fields(d,"stages replicas pages width chunk credit pressure resident urgency")
        p0,p1=d["stages"]
        def price(i,role):
            need(type(i) is int and 0<=i<len(cards),"unknown device")
            kind=cards[i]["kind"]
            need(role in model["price"].get(kind,{}),"unavailable model or stage on device")
            cost=model["price"][kind][role]
            need(len(cost)==(2 if role=="expert" else 3) and all(x>=0 for x in cost) and sum(cost)>0,"bad service")
            return cost
        def route(p,a,b):
            need(p and len(p)==len(set(p)),"need a non-repeating directed path")
            for i in p:
                need(type(i) is int and 0<=i<len(links) and links[i][0]==a,"broken directed path")
                a=links[i][1]
            need(a==b,"wrong path endpoint")
            put(len(p),*(i+(m*len(links) if private else 0) for i in p))
        reps=d["replicas"]
        rows=model["arrivals"]
        need(rows and all(len(x)==7 and x[6]>=0 for x in rows),"invalid pool arrival")
        need(len(set(tuple(x[:2]) for x in rows))==len(rows),"duplicate attempt in model")
        pressure=d.get("pressure","wait")
        need(pressure in ("wait","restart"),"unsupported pressure")
        width=d["width"]
        put(p0,p1,model["bytes"],model["weight"],len(reps),d.get("resident",2*width),int(pressure=="restart"))
        if rules:
            urgent=d.get("urgency",[])
            put(len(urgent))
            for tenant,age,weight in urgent:
                put(tenant,age,weight)
        prices=[price(p0,"p0"),price(p1,"p1")]
        occupants.update((p0,p1))
        quotas[p0]+=d["pages"]
        ready=set()
        for r in reps:
            fields(r,"gate card forward back cold")
            gate,card=r["gate"],r["card"]
            cold=r.get("cold")
            put(gate,card,*price(card,"expert"),0 if cold is None else cold["threshold"])
            route(r["forward"],p0,card)
            route(r["back"],card,p1)
            if cold is None:
                occupants.add(card)
                ready.add(gate)
            else:
                fields(cold,"threshold bytes init_ns lease_ns load")
                need(card not in leased and cold["threshold"]>0,"one positive trigger per cold card")
                leased.add(card)
                put(cold["bytes"],cold["init_ns"],cold["lease_ns"])
                route(cold["load"],-1,card)
        need(all(x[6] in ready for x in rows),"missing static homologous expert")
        put(len(rows),width,d["chunk"],d["credit"],d["pages"],0,0,-1,0,0,int(spec["detail"]))
        for p in prices:
            put(*p)
        for row in rows:
            put(*row)
    need(not occupants.intersection(leased),"cold replica requires a dedicated card")
    need(all(q<=c["pages"] for q,c in zip(quotas,cards)),"P0 KV overcommit")
    with path.open("x") as f:
        prices=links*(len(models) if private else 1)
        if "routing" in arm:
            route_key=arm["routing"]
            need(route_key in ("static","feedback"),"unknown routing")
            print(-3,1 if route_key=="static" else 2,file=f)
        if rules:
            print(-2,file=f)
        print(spec["page_bytes"],len(prices),int(service=="fifo"),int(spec["detail"]),len(cards),len(models),*target,file=f)
        for a,b,base,slope in prices:
            print(base,slope,file=f)
        for i,c in enumerate(cards):
            print(c["rate"],int(i not in occupants),file=f)
        print(*body,sep="\n",file=f)


def records(path):
    with path.open() as f:
        return [{k:int(v) for k,v in row.items()} for row in csv.DictReader(f)]


def score(spec,arm,root):
    sla=spec["sla"]
    stats,=records(root/"pool.csv")
    cards=records(root/"cards.csv")
    cost=sum((c["off_ns"]-c["on_ns"])*c["rate"] for c in cards)
    models=[metrics(root/f"m{i}",s["arrivals"],sla,0) for i,s in enumerate(spec["models"])]
    groups=[t for m in models for t in m["tenants"].values()]
    hits=[Fraction(100*t["first_met"],t["n"]) for t in groups]
    gap=max(hits)-min(hits)
    violations=[]
    if any(m["failed_tenants"] for m in models): violations.append("latency")
    if gap>Fraction(sla["gap_pct"]): violations.append("gap")
    if cost>sla["budget"]: violations.append("budget")
    if "override" in arm: violations.append("intervention")
    if arm["service"]!=spec["service"]: violations.append("control")
    return dict(stats=stats,models=models,cards=cards,cost=cost,first95=max(t["first95"] for t in groups),
                end95=max(t["end95"] for t in groups),gap_pct=float(gap),excluded=violations,eligible=not violations)


def execute(raw,plan,out,binary):
    spec=json.loads(raw,parse_float=Decimal)
    fields(spec,"schema source page_bytes detail calendar service models cards links arms sla")
    fields(spec["sla"],"first_ns end_ns gap_pct budget")
    need(spec["calendar"] in ("direct","split","sweep","lazy","compact") and spec["service"] in ("shared","fifo","private"),"unsupported service")
    need(all(type(spec["sla"][k]) is int and spec["sla"][k]>=0 for k in ("first_ns","end_ns","budget")),"invalid SLA")
    need(type(spec["detail"]) is bool and type(spec["page_bytes"]) is int and spec["page_bytes"]>0,"invalid units")
    for section in ("arms","models"):
        keys=[a["name"] for a in spec[section]]
        need(keys and all(re.fullmatch("[a-z][a-z_0-9]*",k) for k in keys) and len(keys)==len(set(keys)),"invalid names")
    need(not out.exists(),"new output required")
    tmp=out.with_name(out.name+".building")
    tmp.mkdir()
    (tmp/"plan.json").write_bytes(raw)
    binary_id=sha256(binary.read_bytes()).hexdigest()
    results={}
    many=spec["calendar"]=="compact"
    args=[str(binary),"--pool-many"]
    for arm in spec["arms"]:
        k=arm["name"]
        emit(spec,arm,tmp/(k+".pool"))
        if many:
            args.extend([k+".pool",k,spec["calendar"]])
            continue
        single=[str(binary),"--pool",k+".pool",k,spec["calendar"]]
        p=subprocess.run(single,cwd=tmp,text=True,capture_output=True)
        write(tmp/(k+".receipt.json"),dict(argv=single,code=p.returncode,stderr=p.stderr))
        p.check_returncode()
    if many:
        p=subprocess.run(args,cwd=tmp,text=True,capture_output=True)
        write(tmp/"batch.receipt.json",dict(argv=args,code=p.returncode,stderr=p.stderr,clock=p.stdout))
        p.check_returncode()
    for arm in spec["arms"]:
        k=arm["name"]
        results[k]=score(spec,arm,tmp/k)
        if "routing" in arm:
            results[k]["changes"],=records(tmp/k/"changes.csv")
    valid=sorted((v["cost"],v["stats"]["drain_ns"],k) for k,v in results.items() if v["eligible"])
    best=[k for cost,t,k in valid if (cost,t)==valid[0][:2]]
    need(binary_id==sha256(binary.read_bytes()).hexdigest(),"binary changed")
    result=dict(schema=spec["schema"],source=spec["source"],units="ns",input_sha256=sha256(raw).hexdigest(),
                sdk_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),binary_sha256=binary_id,
                decision="infeasible" if not best else "tie" if len(best)>1 else "winner",
                selected=best[0] if len(best)==1 else None,best=best,arms=results)
    write(tmp/"summary.json",result)
    tmp.rename(out)
    return result
