"""Free transfer from source readiness. No trace of future sends or receives is consumed."""
import csv,json,subprocess
from pathlib import Path
from hashlib import sha256
from collections import Counter

def need(ok,msg):
    if not ok:raise ValueError(msg)

def put(path,value):
    path.write_text(json.dumps(value,indent=2)+"\n",encoding="utf8")

def rows(path):
    with path.open(newline="") as f:return list(csv.DictReader(f))

def compile_arm(spec,arm):
    packets=spec["requests"]
    prices=spec["prices"]
    mode=arm["network"]
    need(mode in ("shared","fifo","private","no_queue","flat"),"unsupported discipline")
    join=arm.get("join",[])
    n=len(packets)
    need(n>0 and len({(r["id"],r["attempt"]) for r in packets})==n,"duplicate or missing identity")
    caps=[spec["source_pages"],spec["target_pages"],spec["host_pages"]]
    stage=arm.get("stage",False)
    for r in packets:
        need(0<r["pages"]<=min(caps[:3 if stage else 2]) and r["bytes"]>0,"impossible reservation")
        need(r["ready_ns"]>=0 and ("cancel_ns" not in r or r["cancel_ns"]>=r["ready_ns"]),"bad source clock")
    if join:
        need(sorted(join)==list(range(n)) and not stage and not any("cancel_ns" in r for r in packets),
             "barrier needs a complete order without cancels or spill")
        need(sum(r["pages"] for r in packets)<=min(caps[:2]),"barrier cannot reserve all pages")
    lanes=n if mode=="no_queue" else 1
    caps.extend([1]*lanes)
    jobs=[[0,-1]] if join else [[p["ready_ns"],p.get("cancel_ns",-1)] for p in packets]
    ops=[]
    serial=[{} for _ in packets]
    links=[]
    ids={}
    def link(k,name):
        owner=k if mode in ("private","no_queue") else -1
        key=(owner,name)
        if key not in ids:
            ids[key]=len(links)
            links.append(prices["flat"] if name=="wire" and mode=="flat" else prices[name])
        return ids[key]
    def add(i,name,op,deps,dev=-1,units=1,ns=0,route=()):
        k=len(ops)
        ops.append([op,0 if join else i,dev,k,units,ns,0,units,len(deps),len(route),*deps,*route])
        serial[i][name]=k
        return k
    inbound=[]
    for i,p in enumerate(packets):
        pages=p["pages"]
        dep=[add(i,"delay","C",[],100+i,ns=p["ready_ns"])] if join and p["ready_ns"] else []
        src=add(i,"source","A",dep,0,pages)
        prev=src
        if stage:
            h=add(i,"host","A",[src],2,pages)
            prev=add(i,"offload","N",[h],units=p["bytes"],route=[link(i,"offload")])
            if p.get("hold_ns",0):
                prev=add(i,"residence","C",[prev],100+i,ns=p["hold_ns"])
        dst=add(i,"target","A",[prev],1,pages)
        path=[link(i,k) for k in spec["route"]]
        inbound.append(add(i,"wire","N",[dst],units=p["bytes"],route=path))
    last=None
    for i in join or range(n):
        p=packets[i]
        price=prices["service"][p["profile"]]
        lane=i if lanes>1 else 0
        dep=[inbound[i]]
        if join:dep=[last] if last is not None else inbound
        lock=add(i,"lane","A",dep,3+lane)
        reg=add(i,"register","C",[lock],lane,ns=price["register_ns"])
        ack=add(i,"ack","N",[reg],units=spec["ack_bytes"],route=[link(i,"ack")])
        commit=add(i,"visible","M",[ack])
        add(i,"unlock","R",[commit],serial[i]["source"])
        if stage:add(i,"unpin","R",[commit],serial[i]["host"])
        end=add(i,"consume","C",[commit],lane,ns=price["consume_ns"])
        add(i,"release","R",[end],serial[i]["target"])
        last=add(i,"leave","R",[end],lock)
    header=[spec["page_bytes"],len(links),len(caps),len(jobs),len(ops)]
    plan=[header,*links,*[[x,-1,0] for x in caps],*jobs,*ops]
    return "".join(" ".join(map(str,r))+"\n" for r in plan),serial

def audit(spec,folder,index):
    tasks={int(r["serial"]):r for r in rows(folder/"tasks.csv")}
    jobs=rows(folder/"jobs.csv")
    used={}
    epochs={}
    held=Counter()
    released={}
    for r in rows(folder/"pages.csv"):
        bank,slot,gen,k=[int(r[f]) for f in ("bank","slot","generation","serial")]
        key=(bank,slot)
        if r["event"]=="hold":
            need(key not in used and gen==epochs.get(key,0)+1,"aliased or stale page")
            epochs[key]=gen
            used[key]=(k,gen)
            held[k]+=1
        else:
            need(used.pop(key)==(k,gen),"unmatched release")
            released[k]=int(r["time_ns"])
    need(not used,"undrained pages")
    shared=0
    served=Counter()
    for r in rows(folder/"slices.csv"):
        shared+=int(r["weight"])<int(r["total_weight"])
        served[int(r["serial"]),int(r["hop"])]+=float(r["served_bytes"])
    records=[]
    for p,x in zip(spec["requests"],index,strict=True):
        def at(k,col="end_ns"):return int(tasks[x[k]][col])
        job=jobs[int(tasks[x["source"]]["job"])]
        cancelled=bool(int(job["cancelled"]))
        for k in ("wire","offload","ack"):
            if k not in x or at(k)<0:continue
            for hop in range(len(spec["route"]) if k=="wire" else 1):
                need(abs(served[x[k],hop]-(spec["ack_bytes"] if k=="ack" else p["bytes"]))<.01,"payload imbalance")
        for k in ("source","host","target"):
            if k in x and at(k)>=0:
                need(held[x[k]]==p["pages"],"reservation size")
                done=at("release" if k=="target" else "unlock")
                need(released[x[k]]==(done if done>=0 else int(job["end_ns"])),"premature recycling")
        if at("visible")>=0:
            need(at("visible")==at("ack")==at("unlock") and at("ack")<=at("consume"),"publication order")
        else:need(cancelled and at("consume")<0,"unpublished consume")
        records.append(dict(id=p["id"],attempt=p["attempt"],ready=p["ready_ns"],source=at("source"),
              reserved=at("target"),send=at("wire","start_ns"),receive=at("wire"),
              inject=at("register","start_ns"),registered=at("register"),ack=at("ack"),visible=at("visible"),
              last=at("consume") if not cancelled else -1,cancelled=cancelled,
              unlocked=released.get(x["source"]),recycled=released.get(x["target"]),
              drain=int(job["end_ns"]) if cancelled else at("release")))
    return dict(records=records,shared_slices=shared,holds=sum(held.values()),reused=sum(n-1 for n in epochs.values()),
                drained_ns=max(int(j["end_ns"]) for j in jobs))

def execute(raw,plan,out,binary):
    spec=json.loads(raw)
    need(not out.exists(),"new destination required")
    work=out.with_name(out.name+".building")
    work.mkdir()
    (work/"plan.json").write_bytes(raw)
    result=dict(schema=spec["schema"],units="ns",source=spec["source"],input_sha256=sha256(raw).hexdigest(),
                sdk_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),binary_sha256=sha256(binary.read_bytes()).hexdigest(),
                arms={})
    for a in spec["arms"]:
        k=a["name"]
        need(k.isascii() and k.isidentifier() and k not in result["arms"],"invalid arm")
        text,index=compile_arm(spec,a)
        (work/(k+".plan")).write_text(text,encoding="ascii")
        put(work/(k+".commands.json"),index)
        argv=[str(binary),k+".plan",k,"fifo" if a["network"]=="fifo" else "weighted","--pages"]
        p=subprocess.run(argv,cwd=work,capture_output=True,text=True)
        put(work/(k+".receipt.json"),dict(argv=argv,exit=p.returncode,stderr=p.stderr))
        p.check_returncode()
        result["arms"][k]=audit(spec,work/k,index)
    put(work/"summary.json",result)
    work.rename(out)
    return result
