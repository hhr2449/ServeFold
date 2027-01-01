"""Native disaggregated service with collective traffic competing for KV bandwidth."""
from pathlib import Path
from decimal import Decimal
from collections import defaultdict
import argparse,csv,json,hashlib,os,struct,subprocess

BINARY=Path(__file__).resolve().parents[1]/"bin"/("j2_23.exe" if os.name=="nt" else "j2_23")
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def need(ok,why):
    if not ok:raise ValueError(why)
def save(p,x):
    p.write_text(json.dumps(x,indent=2,ensure_ascii=False)+"\n",encoding="utf8")
def read(p):
    with p.open(encoding="ascii",newline="") as f:return list(csv.DictReader(f))
def write(p,items):
    with p.open("x",encoding="ascii") as f:
        for row in items:print(*row,file=f)
def trace(p,rows):
    # Page identity is the whole prefix, including the parent.
    keys={}
    body=[]
    prev=-1
    for a in rows:
        need(not a.keys()-{"at","p","d","keys","src","dst","cancel"},"unknown request field")
        t,n,m=a["at"],a["p"],a["d"]
        need(0<=t and prev<=t and n>0 and m>0 and n+m<=524288,"unordered clock or invalid context")
        prev=t
        indices=[]
        k=-1
        for label in a.get("keys",[]):
            need(type(label) in (str,int),"expected page label")
            k=keys.setdefault((k,label),len(keys))
            indices.append(k)
        need(len(indices)*16<=n,"partial page must remain private")
        body.append(struct.pack("<q5i",t,n,m,-1,0,len(indices))+struct.pack("<%di"%len(indices),*indices))
    with p.open("xb") as f:
        f.write(struct.pack("<4siii",b"KVT1",1,len(keys),len(keys)))
        f.write(struct.pack("<i",1)*len(keys))
        f.write(struct.pack("<i",len(body)))
        f.writelines(body)

def compile_plan(c,work):
    need(c["schema"]=="ServeFold.j2/1","unknown j2 schema")
    need(not c.keys()-{"schema","source","p","d","requests","wire","cache","host_pages","compute","audit"},"unknown J2 field")
    p,d,w=c["p"],c["d"],c["wire"]
    n=c["requests"]
    need(p and d and n,"empty pool or requests")
    need(all(len(x)==6 for x in p) and all(len(x)==4 for x in d),"expected P6 and D4 prices")
    need(not w.keys()-{"page_bytes","ns_per_page","setup_ns","policy","hops","paths"},"unknown wire field")
    page,rate=w["page_bytes"],w["ns_per_page"]
    setup=w.get("setup_ns",0)
    need(page>0 and rate>=0 and setup>=0,"invalid link price")
    modes={"shared":(1,0),"fifo":(0,0),"pages":(1,1),"long_first":(1,2)}
    shared,policy=modes[w.get("policy","shared")]
    if "paths" in w:
        need("compute" not in c,"grouped paths require PD-only communication")
        paths=w["paths"]
        need(set(paths)=={"groups","prices"},"expected path groups and prices")
        g,rates=paths["groups"],paths["prices"]
        need(len(g)==len(p) and all(len(row)==len(d) for row in g),"wrong path matrix")
        need(all(type(x) is int for row in g for x in row) and
             {x for row in g for x in row}==set(range(len(rates))),"path groups must start at zero with no gaps")
        need(all(type(t) is int and 0<t<2**63 for t in rates),"positive path ns_per_page required")
        write(work/"paths.cfg",[[len(rates)],rates,*g])
    collective=c.get("compute",{})
    need(not collective.keys()-{"p","d","serial","split"},"unknown compute field")
    pbytes=collective.get("p",[0,0])
    dbytes=collective.get("d",[0,0])
    need(len(pbytes)==len(dbytes)==2 and min(*pbytes,*dbytes)>=0,"invalid collective price")
    cache,budget=c.get("cache",["local",0])
    mode=["local","demand","prefetch"].index(cache)
    need(bool(mode)==(budget>0) and budget>=0,"use positive budget for migration only")
    trace(work/"requests.kvt",n)
    jobs=[]
    blocked=[]
    for i,r in enumerate(n):
        a=r.get("src",0)
        b=r.get("dst",0 if r["d"]>1 else -1)
        need(0<=a<len(p) and (0<=b<len(d) if r["d"]>1 else b==-1),"route outside pools")
        t=r.get("cancel",-1)
        need(t==-1 or t>r["at"],"cancel must follow arrival")
        jobs.append([a,b,t])
        if (r["p"]+15)//16>p[a][0]:blocked.append([i,"source_pages"])
        if b>=0 and (r["p"]+r["d"]+14)//16>d[b][0]:blocked.append([i,"destination_pages"])
        if not rate and (b>=0 or any(pbytes)):blocked.append([i,"link_down"])
    if blocked:return blocked
    write(work/"cluster.cfg",[[len(p),len(d),setup,max(rate,1),1,1,"least"],*p,*d,[1]])
    write(work/"wire.cfg",[[page,c.get("host_pages",1),setup,max(rate,1),shared,policy,
          int(collective.get("split",False)),int(collective.get("serial",False)),w.get("hops",1),
          mode,budget,int(c.get("audit",True))],pbytes,dbytes,[len(n)],*jobs])
    return []

def summarize(c,work):
    def ints(name):return [{k:int(v) for k,v in z.items()} for z in read(work/(name+".csv"))]
    commands,batches=ints("commands"),ints("batches")
    real=ints("requests")
    cancelled=ints("cancelled")
    times={x["id"]:x for x in real}
    need(sorted([x["id"] for x in real+cancelled])==list(range(len(c["requests"]))),"identity mismatch")
    transfer={r["serial"]:r["bytes"] for r in commands}
    packets={r["ticket"]:r["bytes"] for r in batches if r["bytes"]}
    need(not transfer.keys()&packets.keys(),"packet identity collision")
    sizes={**transfer,**packets}
    totals=defaultdict(Decimal)
    busy=defaultdict(set)
    shared=set()
    for r in read(work/"slices.csv"):
        sid=int(r["serial"])
        hop=int(r["hop"])
        totals[sid,hop]+=Decimal(r["bytes"])
        interval=(int(r["link"]),int(r["start_ns"]),int(r["end_ns"]))
        busy[interval[0]].add(interval[1:])
        if int(r["total_weight"])>int(r["weight"]):shared.add(interval)
    paths={r["serial"]:c["wire"].get("hops",1) if not r["kind"] else 1 for r in commands}
    need(set(totals)=={(k,h) for k in sizes for h in range(paths.get(k,1))},"unpaid hop")
    for (k,h),v in totals.items():need(abs(v-sizes[k])<Decimal(".0001"),"hop conservation")
    for x in real:
        if x["output"]>1:
            need(x["first_ns"]<=x["reserve_ns"]<=x["ready_ns"]<=x["decode_ns"]<=x["finish_ns"],"impossible decode")
    grants=ints("grants")
    published={int(x["id"]):int(x["time_ns"]) for x in read(work/"events.csv") if x["event"]=="publish"}
    for x in grants:
        if x["stage"]:need(x["start_ns"]>=published[x["id"]],"decode before registration")
    dma={x["serial"]:x for x in commands}
    terminal={m["serial"]:m for m in ints("moves") if m["state"]}
    need(terminal.keys()=={s for s,x in dma.items() if x["kind"]==3},"unfinished migration")
    hits=defaultdict(int)
    for m in terminal.values():
        x=dma[m["serial"]]
        need((m["dst"],m["key"],m["time_ns"])==(x["d"],x["key"],x["end_ns"]) and
             m["dst"]==c["requests"][m["id"]].get("dst",0),"migration target or time mismatch")
    for o in ints("origins"):
        x=dma[o["serial"]]
        need((x["kind"],x["d"])==(o["kind"],o["d"]),"wrong page source")
        if o["kind"]==3:
            need(terminal[o["serial"]]["state"] in (1,2) and x["key"]==o["key"] and
                 x["end_ns"]<=o["time_ns"],"unpublished migration")
        else:need(x["id"]==o["id"],"wrong host restore")
        hits[o["kind"],o["id"]]+=o["pages"]
    for r in ints("reservations"):
        need(r["restored_pages"]==hits[2,r["id"]] and r["hit_pages"]>=hits[3,r["id"]],"wrong page count")
        need(r["hit_pages"]+r["restored_pages"]+r["pd_pages"]==r["prompt_pages"],"inconsistent hit accounting")
    return dict(status="complete",completed=len(times),cancelled=len(cancelled),dma_bytes=sum(transfer.values()),
        dma_by_kind={name:sum(x["bytes"] for x in commands if x["kind"]==k)
                     for k,name in enumerate(("pd","write","read","migration"))},
        migrated_hit_pages=sum(n for (k,_),n in hits.items() if k==3),
        device_bytes=sum(packets.values()),wire_bytes=sum(round(x) for x in totals.values()),
        busy_ns={str(k):sum(b-a for a,b in group) for k,group in busy.items()},
        shared_ns=sum(b-a for _,a,b in shared),barrier_wait_ns=sum(x["end_ns"]-x["compute_end_ns"] for x in batches),
        reserve_wait_ns=sum(x["reserve_ns"]-x["first_ns"] for x in real if x["output"]>1),
        decode_wait_ns=sum(x["decode_ns"]-x["ready_ns"] for x in real if x["output"]>1),
        drain_ns=int(read(work/"resources.csv")[-1]["time_ns"]))


def staged(spec,work,binary):
    from device23 import quote,timeline
    need(not spec.keys()-{"schema","clock","window","wire","rule","release","admission","capacity_bytes"},"unknown staging field")
    clock,w=spec["clock"],spec["window"]
    need(set(w)=={"kv","target","lag","local","local_at","ttft_ns","e2e_ns"},"expected one staging window")
    arrive=[*w["lag"],w["local_at"]]
    need(len(arrive)==3 and len(w["kv"])==2 and w["kv"][0]<w["kv"][1],"short, long, local required")
    rule=["ready","urgent","long"].index(spec["rule"])
    protect=["arrival","protect_long"].index(spec["admission"])
    late=["published","released"].index(spec["release"])
    cap=spec["capacity_bytes"]
    link=spec["wire"]
    mode=["private","shared","fifo"].index(link["mode"])
    size,ns,setup=1,1,0
    if mode:
        need(set(link)=={"mode","unit_bytes","ns_per_unit","setup_ns"},"invalid common wire")
        size,ns,setup=link["unit_bytes"],link["ns_per_unit"],link["setup_ns"]
    else:need(set(link)=={"mode"},"private wire uses calibrated price")
    need(all(type(t) is int and 0<=t<2**63 for t in
             [*arrive,w["ttft_ns"],w["e2e_ns"],w["local"],cap,ns,setup,size])
         and 0<size<2**31,"invalid time or capacity")
    q=[quote(clock,k,w["target"]) for k in w["kv"]]
    a,b=clock["local"]
    n,k=b["tokens"]-a["tokens"],w["local"]-a["tokens"]
    if not 0<=k<=n or any(x["status"]!="priced" for x in q):
        return dict(status="refused",reason="outside_calibration")
    local={key:((n-k)*a[key]+k*b[key]+n//2)//n for key in ("first","finish","released")}
    need(0<local["first"]<=local["finish"]<=local["released"],"local stage order")
    if not ns:return dict(status="blocked",reason="link_down")
    if cap<q[1]["bytes"]:
        return dict(status="blocked",reason="packet_exceeds_capacity",id=1,required_bytes=q[1]["bytes"])
    cfg=[[rule,protect,late,cap,mode,size,ns,setup]]
    for i,x in enumerate(q):
        need(all(type(x[s]) is int and x[s]>0 for s in x if s.endswith("_ns")),"positive stage prices required")
        e=timeline(x,0,0,0)
        cfg.append([arrive[i],x["bytes"],x["transfer_ns"],e["published"],e["released"]])
    cfg.append([arrive[2],0,0,0,local["released"]])
    write(work/"stage.cfg",cfg)
    binary(["--staging"])
    rows=read(work/"staging.csv")
    paid=defaultdict(Decimal)
    busy=set()
    overlap=set()
    for r in read(work/"wire.csv"):
        paid[int(r["id"])]+=Decimal(r["bytes"])
        slot=int(r["link"]),int(r["start_ns"]),int(r["end_ns"])
        busy.add(slot)
        if mode==1 and int(r["contenders"])>1:overlap.add(slot)
    by={}
    order=[]
    held=set()
    reserved=0
    peak=0
    source=0
    volume=0
    prev=0
    for r in rows:
        i,t,name=int(r["id"]),int(r["time_ns"]),r["event"]
        volume+=reserved*(t-prev)
        prev=t
        if name=="reserved":held.add(i)
        if name=="free":held.remove(i)
        if name=="start":order.append(i)
        reserved=int(r["occupied_bytes"])
        need(reserved==sum(q[j]["bytes"] for j in held)<=cap,"staging accounting")
        peak=max(peak,reserved)
        source=max(source,int(r["source_bytes"]))
        by[name,i]=t
    for i in (0,1):
        issued=("reserved",i) in by
        need(issued==(("received",i) in by) and abs(paid[i]-(q[i]["bytes"] if issued else 0))<Decimal(".0001"),
             "stage transfer conservation")
    common=dict(order=order,peak_bytes=peak,source_peak_bytes=source,byte_ns=volume,
        wire_bytes=sum(x["bytes"] for i,x in enumerate(q) if ("reserved",i) in by),
        link_ns=sum(b-a for _,a,b in busy),shared_ns=sum(b-a for _,a,b in overlap))
    if rows[-1]["event"]=="cycle":
        need(held=={0} and not order and rule==2,"unexpected hold cycle")
        return dict(status="blocked",reason="staging_cycle",held_by=0,waiting_for=1,
            since_ns=arrive[1],
            remaining_bytes=cap-reserved,required_bytes=q[1]["bytes"],**common)
    events=[]
    for i in range(3):
        t=by["start",i]
        if i==2:
            e=dict(start=t,wait=t-arrive[i],**{k:t+v for k,v in local.items()})
        else:
            e=timeline(q[i],by["reserved",i],t,by["received",i])
            need(e[spec["release"]]==by["free",i],"wrong release boundary")
        need(e["start"]==t and e["released"]==by["released",i] and e["wait"]>=0,"decoder timeline")
        events.append(e)
    ttft=[e["first"]-a for e,a in zip(events,arrive)]
    e2e=[e["finish"]-a for e,a in zip(events,arrive)]
    ok=[a<=w["ttft_ns"] and b<=w["e2e_ns"] for a,b in zip(ttft,e2e)]
    need(not held and not int(rows[-1]["source_bytes"]),"incomplete stage drain")
    return dict(status="complete",events=events,drain_ns=prev,ttft_ns=ttft,e2e_ns=e2e,ok=ok,
        reserve_wait_ns=[events[i]["sent"]-arrive[i] for i in (0,1)],
        score=[ok.count(False),sum(e2e)+e2e[1]],**common)

def run(config,out):
    src,out=Path(config),Path(out)
    raw=src.read_bytes()
    spec=json.loads(raw)
    need(not out.exists(),"new output required")
    tmp=out.with_name(out.name+".building")
    tmp.mkdir()
    (tmp/"config.json").write_bytes(raw)
    def binary(args):
        p=subprocess.run([BINARY,*args],cwd=tmp,capture_output=True,text=True)
        save(tmp/"receipt.json",dict(exit=p.returncode,error=p.stderr,binary_sha256=sha(BINARY)))
        if p.returncode:raise RuntimeError(p.stderr.strip())
    if spec["schema"]=="ServeFold.j2compare/1":
        import pdcompare23
        result=pdcompare23.compare(spec,tmp,run,src)
        result["compare_sha256"]=sha(Path(pdcompare23.__file__))
        if "explain" in spec:
            import pdexplain23
            result["explanation"]=pdexplain23.diagnose(tmp,result,spec["explain"],tmp)
    elif spec["schema"]=="ServeFold.j2explain/1":
        import pdexplain23
        need(set(spec)=={"schema","comparison","candidates"},"expected comparison directory and candidate pair")
        parent=src.parent/spec["comparison"]
        report=json.loads((parent/"summary.json").read_bytes())
        need(report["schema"]=="ServeFold.j2compare/1" and report["input_sha256"]==sha(parent/"config.json"),
             "comparison source mismatch")
        result=dict(status="diagnosis",explanation=pdexplain23.diagnose(parent,report,spec["candidates"],tmp))
    elif spec["schema"]=="ServeFold.j2online/1":
        import onlinepd23
        need(not spec.keys()-{"schema","clock","window","sensitivity"},"unexpected online field")
        result=onlinepd23.predict(spec["clock"],spec["window"])
        result.update(status="forecast",online_sha256=sha(Path(onlinepd23.__file__)))
        if "sensitivity" in spec:
            import pdinterval23
            result["sensitivity"]=pdinterval23.intervals(spec["clock"],spec["window"],spec["sensitivity"])
            result["interval_sha256"]=sha(Path(pdinterval23.__file__))
    elif spec["schema"]=="ServeFold.j2staging/1":
        result=staged(spec,tmp,binary)
    else:
        blocked=compile_plan(spec,tmp)
        if blocked:result=dict(status="blocked",reason=blocked)
        else:
            binary(["--paths"] if "paths" in spec["wire"] else [])
            result=summarize(spec,tmp)
    result.update(schema=spec["schema"],unit="ns",input_sha256=sha(src),sdk_sha256=sha(Path(__file__)))
    save(tmp/"summary.json",result)
    tmp.rename(out)
    return result

def cli(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config",required=True)
    p.add_argument("--out",required=True)
    a=p.parse_args(argv)
    print(json.dumps(run(a.config,a.out)))
if __name__=="__main__":
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    cli()
