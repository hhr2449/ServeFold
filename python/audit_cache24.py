"""Small hand-derived prefill-cache checks for installed live24. All prices in ns."""
import argparse
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
import subprocess


def req(name, n, at=0, keys=(), out=2, **extra):
    return dict(id=name, p=n, d=out, floor_ns=at, keys=list(keys), **extra)


def config(*rows, np=1, nd=1, capacity=8, width=1, rate=4, pin=None, route="least", **extra):
    spec = dict(schema="ServeFold.live24/1", source="synthetic H-R2", route=route,
                p=[[capacity,width,0,1,64,64] for _ in range(np)], d=[[16,1,3,0] for _ in range(nd)],
                wire=dict(page_bytes=4, ns_per_page=rate), requests=list(rows), prefill_cache=True, **extra)
    if pin:
        spec["override"] = dict(id=pin[0], p=pin[1], attempt=0)
    return spec


def exp(name, work, first, end, dhit=0, p=0, d=0, *, attempt=0, cancel=False):
    # Unissued PD traffic is distinguished by the absence of a reservation.
    return (name, attempt, p, d, work, first, end, dhit, cancel)


def catalog():
    a = req("A",33,keys="ab")
    a_ok = exp("A",33,33,48)
    for n, work, first, finish, dh in [
            (15,15,75,82,0), (16,16,76,79,1), (17,1,61,68,1),
            (31,15,75,82,1), (32,16,76,79,2), (33,1,61,68,2)]:
        b = req("B",n,60,"ab"[:n//16])
        yield f"R01-{n}", config(a,b), [a_ok,exp("B",work,first,finish,dh)]
    for n, first, finish in [(15,47,58),(16,31,38)]:
        src = req("A",n,keys="a" if n==16 else "")
        yield f"R01-producer{n}", config(src,req("B",17,30,"a")), [
            exp("A",n,n,n+7),exp("B",first-30,first,finish,n-15)]
    spec = config(a,req("B",33,80,"ab"))
    spec["p"][0] = [8,1,2,1,64,8]
    yield "R01-chunks",spec,[exp("A",33,43,58),exp("B",1,83,90,2)]
    for keys, work, first, finish, dh in [("cb",33,93,108,0),("ac",17,77,88,1)]:
        yield f"R02-{keys}",config(a,req("B",33,60,keys)),[a_ok,exp("B",work,first,finish,dh)]
    yield "R02-types",config(req("A",33,keys=[7,"b"]),req("B",33,60,["7","b"])),[
        a_ok,exp("B",33,93,108)]
    for p, d, finish in [(0,0,68),(0,1,76),(1,0,100),(1,1,108)]:
        spec = config(dict(a,decoder=0),req("B",33,60,"ab",decoder=d),np=2,nd=2,pin=("B",p))
        yield f"R03-{p}{d}",spec,[a_ok,exp("B",33 if p else 1,93 if p else 61,finish,0 if d else 2,p,d)]
    spec = config(dict(a,decoder=0),req("B",33,60,"ab",decoder=0),np=2,nd=2,pin=("B",0))
    del spec["prefill_cache"]
    yield "R03-off",spec,[a_ok,exp("B",33,93,100,2)]
    def local(name, n, at, keys=""):
        return req(name,n,at,keys,out=1)
    for cap, route, p, work, finish in [(2,"prefix",0,17,63),(3,"prefix",0,1,47),(2,"least",1,17,57)]:
        spec = config(local("A",17,0,"a"),local("B",17,20,"b"),local("T",8,38),
                      local("C",17,40,"a"),np=2,nd=2,capacity=cap,pin=("B",0),route=route)
        yield f"R04-{route}{cap}",spec,[exp("A",17,17,17,d=-1),exp("B",17,37,37,d=-1),
                                       exp("T",8,46,46,d=-1),exp("C",work,finish,finish,p=p,d=-1)]
    for stop in (False, True):
        src = req("A",17,keys="a",decoder=0)
        if stop:
            src["cancel_ns"] = 21
        spec = config(src,req("B",17,18,"a",decoder=1),nd=2,capacity=3,rate=8)
        yield "R10-cancel" if stop else "R05-read",spec,[
            exp("A",17,17,47 if stop else 50,cancel=stop),exp("B",1,19,52,d=1)]
    for stop in (8,20,25,28):
        spec = config(req("A",17,keys="a",cancel_ns=stop),req("B",17,30,"a"))
        if stop == 8:
            expected = [exp("A",17,-1,17,d=-1,cancel=True),exp("B",17,47,58)]
        elif stop == 28:
            expected = [exp("A",17,17,28),exp("B",1,31,38,1)]
        else:
            expected = [exp("A",17,17,25,cancel=True),exp("B",1,31,42)]
        yield f"R06-{stop}",spec,expected
    yield "R06-held",config(req("A",17,keys="a",cancel_ns=20),local("C",1,21),capacity=2),[
        exp("A",17,17,25,cancel=True),exp("C",1,26,26,d=-1)]
    for cap, t, p, work, finish in [(2,21,0,17,54),(2,22,1,17,39),(3,22,0,1,38)]:
        spec = config(local("A",17,0,"a"),local("B",17,20,"b"),local("C",17,t,"a"),
                      np=2,nd=2,capacity=cap,route="resident",feedback_ns=2,pin=("B",0))
        yield f"R07-{cap}-{t}",spec,[exp("A",17,17,17,d=-1),exp("B",17,37,37,d=-1),
                                    exp("C",work,finish,finish,p=p,d=-1)]
    for at in (0,16,17):
        spec = config(req("A",17,keys="a",decoder=0),req("B",17,at,"a",decoder=1),nd=2,width=2,capacity=4)
        expected = ([exp("A",17,17,35),exp("B",1,18,36,d=1)] if at else
                    [exp("A",17,34,53),exp("B",17,34,53,d=1)])
        yield f"R08-{at}",spec,expected
    for enabled in (False,True):
        spec = config(req("R",17,keys="a",model_timeout_ns=20,retries=1),
                      req("S",1,out=1,parents=[dict(id="R",lag_ns=1)]),slo=dict(ttft_ns=29,e2e_ns=36))
        initial = exp("R",17,17,28)
        if enabled:
            yield "R09-on",spec,[initial,exp("R",1,29,36,1,attempt=1),exp("S",1,38,38,d=-1)]
        else:
            del spec["prefill_cache"]
            yield "R09-off",spec,[initial,exp("R",17,45,52,1,attempt=1)]
    for root_key, label in [(None,"gap"),("a","restored"),("c","other")]:
        restore = root_key == "a"
        plan = [req("S",17,keys="a",decoder=0),req("B",33,30,"ab",decoder=0),local("T",17,60,"z")]
        expected = [exp("S",17,17,28),exp("B",17,47,58,1),exp("T",17,77,77,d=-1)]
        if root_key:
            plan.append(local("F",16,80,root_key))
            expected.append(exp("F",16,96,96,d=-1))
        plan.append(req("C",33,100,"ab",decoder=1))
        expected.append(exp("C",1,101,116,d=1) if restore else exp("C",33,133,148,d=1))
        yield "R11-"+label,config(*plan,nd=2,capacity=3),expected
        yield "R11-view-"+label,config(*plan,nd=2,capacity=3,route="resident"),expected
    for stop in (False, True):
        src = req("A",17,keys="a")
        if stop:
            src["cancel_ns"] = 30
        spec = config(src,req("B",17,18,"a"),capacity=2)
        spec["wire"].update(hops=2,setup_ns=1)
        yield "R12-"+("cancel" if stop else "ok"),spec,[
            exp("A",17,17,35 if stop else 38,cancel=stop),exp("B",1,36,57 if stop else 49,0 if stop else 1)]


    for host,n,stop in [(2,17,0),(2,17,79),(1,17,0),(2,16,0),(2,16,92)]:
        c = req("C",n,70,"a")
        if stop:
            c["cancel_ns"]=stop
        spec = config(req("A",17,keys="a"),req("B",17,30,"b"),c,host_pages=host,capacity=4)
        spec["d"][0][0]=2
        work,first,finish = (1,71,86) if n==17 else (16,86,97)
        yield f"R14-{host}-{n}-{stop}",spec,[exp("A",17,17,28),exp("B",17,47,62),
            exp("C",work,first,finish-3 if stop else finish,cancel=bool(stop))]
    for n,stop,t in [(17,0,38),(17,20,42),(16,0,49)]:
        src = req("A",17,keys="a",out=1)
        if stop:
            src["cancel_ns"]=stop
        spec = config(src,req("B",n,30,"a",out=1),first_token="D")
        yield f"R15-{n}-{stop}",spec,[
            exp("A",17,-1,25,cancel=True) if stop else exp("A",17,28,28),
            exp("B",1 if n==17 else 16,t,t,0 if stop else 1)]
    yield "R16-retry",config(req("R",17,model_timeout_ns=20,retries=1),
          req("S",1,out=1,parents=[dict(id="R",lag_ns=1)]),route="resident"),[
        exp("R",17,17,28),exp("R",1,29,36,1,attempt=1),exp("S",1,38,38,d=-1)]
    yield "R16-distinct",config(req("R",17),req("S",17,30),route="resident"),[
        exp("R",17,17,28),exp("S",17,47,58)]
    for at,delay,p,t in [(16,0,0,50),(17,1,1,34)]:
        spec = config(local("A",16,0,"a"),local("B",17,16,"b"),local("C",17,at,"a"),
                      np=2,capacity=2,route="resident",feedback_ns=delay,pin=("B",0))
        yield f"V01-{at}",spec,[exp("A",16,16,16,d=-1),exp("B",17,33,33,d=-1),
                                exp("C",17,t,t,d=-1,p=p)]
    keys=list(range(65))
    spec = config(local("S",1008,0,keys[:63]),local("Q",16,1010,"q"),local("A",1041,1027,keys),
                  local("B",1040,1060,keys),local("C",1041,1076,keys),
                  local("X",1041,1077,keys[:64]+["x"]),capacity=68,route="resident")
    spec["p"][0][-2:] = [2048,2048]
    yield "V02",spec,[exp(name,work,end,end,d=-1) for name,work,end in [
        ("S",1008,1008),("Q",16,1026),("A",33,1060),("B",16,1076),("C",1,1077),("X",17,1094)]]
    yield from batch_cases()


def batch_cases():
    """B01-B08 charge all granted work even when a participant is cancelled."""
    def batch(*items, width=2, cap=8, budget=64, **extra):
        spec = config(*items, width=width, capacity=cap, prefill_coalesce=True, **extra)
        spec["p"][0][-2:] = [budget, budget]
        return spec

    def local(name,n,keys,at=0,**extra):
        return req(name,n,at,keys,out=1,**extra)

    def done(name,work,t):
        return exp(name,work,t,t,d=-1)

    def stopped(name,work,t):
        return exp(name,work,-1,t,d=-1,cancel=True)

    src = req("A",17,keys="a",decoder=0)
    dst = req("B",17,keys="a",decoder=1)
    yield "B01",batch(src,dst,nd=2),[exp("A",17,18,37),exp("B",1,18,37,d=1)]
    yield "B01-off",dict(batch(src,dst,nd=2),prefill_coalesce=False),[
        exp("A",17,34,53),exp("B",17,34,53,d=1)]
    yield "B02",batch(src,dst,nd=2,cap=3),[exp("A",17,17,35),exp("B",1,18,36,d=1)]
    yield "B03",batch(local("A",32,"ab"),local("B",32,"ab")),[done("A",32,48),done("B",16,48)]
    yield "B04",batch(local("A",33,"ab"),local("B",33,"cb"),budget=96),[
        done("A",33,66),done("B",33,66)]
    yield "B05",batch(local("A",17,"a"),local("B",33,"ab"),local("C",49,"abc"),
                      local("D",49,"abc",51),width=3,cap=9),[
        done("A",17,51),done("B",17,51),done("C",17,51),done("D",1,52)]
    for cancel in ("A","B","AB","future"):
        rows = [local(name,17,"a") for name in "AB"]
        for row in rows:
            if row["id"] in cancel:
                row["cancel_ns"] = 1
        if cancel=="future":
            rows[0]["cancel_ns"]=100
        yield "B06-"+cancel,batch(*rows,local("C",17,"a",19)),[
            stopped("A",17,18) if "A" in cancel else done("A",17,18),
            stopped("B",1,18) if "B" in cancel else done("B",1,18),
            done("C",17,36) if cancel=="AB" else done("C",1,20)]
    for cancel in (False,True):
        a = local("A",17,"a")
        if cancel:
            a["cancel_ns"]=12
        yield "B07-"+("cancel" if cancel else "split"),batch(a,local("B",17,"a"),budget=16),[
            stopped("A",16,16) if cancel else done("A",17,18),
            done("B",17,33) if cancel else done("B",1,18)]
    yield "B07-unaligned",batch(local("A",33,"ab"),local("B",33,"ab",1),budget=18),[
        done("A",33,34),done("B",1,34)]
    for cancel in ("A","B"):
        rows = [req(name,17,keys="a") for name in "AB"]
        rows["AB".index(cancel)]["cancel_ns"]=1
        yield "B08-"+cancel,batch(*rows,req("C",17,33,"a"),
            local("K",17,"a",parents=[dict(id="C",lag_ns=0)]),route="resident"),[
                stopped("A",17,18) if cancel=="A" else exp("A",17,18,29),
                stopped("B",1,18) if cancel=="B" else exp("B",1,18,29),
                exp("C",1,34,41,1),done("K",1,42)]
    for cancel in ("A","B","AB"):
        rows = [local("A",33,"ab"),local("B",33,"ab",1)]
        for r in rows:
            if r["id"] in cancel:
                r["cancel_ns"]=19
        yield "B09-"+cancel,batch(*rows,local("C",33,"ab",35),budget=18,route="resident"),[
            stopped("A",33,34) if "A" in cancel else done("A",33,34),
            stopped("B",1,34) if "B" in cancel else done("B",1,34),
            done("C",33,68) if cancel=="AB" else done("C",1,36)]


def batch_shares(case, folder):
    # time, worker, consumer, producer, start page, count
    first = (0,0,1,0,0,1)
    expected = []
    if case in ("B01","B03") or case.startswith(("B06-","B08-")):
        expected = [first]
    elif case=="B05":
        expected = [first,(0,0,2,0,0,1),(0,0,2,1,1,1)]
    elif case=="B07-split":
        expected = [(16,0,1,0,0,1)]
    elif case=="B07-unaligned" or case.startswith("B09-"):
        expected = [(18,0,1,0,0,2)]
    keys = ("time_ns","p","id","producer","start_page","pages")
    spans = read(folder,"batch_share")
    eq("producer spans",[tuple(int(r[k]) for k in keys) for r in spans],expected)
    eq("pages carried into batch",[int(r["prior_pages"]) for r in spans],
       [int(t>0) for t,*_ in expected])
    if case.startswith("B09-"):
        both = case=="B09-AB"
        owner = 2 if both else int(case=="B09-A")
        eq("carried-prefix visibility",[int(r["resident_pages"]) for r in read(folder,"resident")],
           [0,0,0 if both else 2])
        eq("carried-prefix owner",
           [(int(x["time_ns"]),int(x["owner_dispatch_id"]),int(x["page_index"]))
            for x in read(folder,"resident_events")],
           [(68 if both else 34,owner,page) for page in (0,1)])
    if case.startswith("B08-"):
        views = read(folder,"resident")
        eq("released views",[int(r["resident_pages"]) for r in views],[0,0,1,1])
        events = read(folder,"resident_events")
        fields = ("time_ns","p","owner_dispatch_id","page_index","present")
        eq("surviving publisher",[tuple(int(r[k]) for k in fields) for r in events],
           [(18,0,int(case=="B08-A"),0,1)])
    shared = defaultdict(int)
    for _,_,i,_,_,pages in expected:
        shared[i] += pages
    return shared


def read(folder, table):
    with (folder / (table+".csv")).open(encoding="utf8", newline="") as stream:
        return list(csv.DictReader(stream))


def eq(label, actual, expected):
    if actual != expected:
        raise ValueError(f"{label}: expected {expected}, received {actual}")


def check_sources(rows, leases, reservations, admissions, memory):
    # Rebuild each worker's physical page set from its active logical leases.
    # A not-yet-published suffix has a distinct identity for every writer.
    # The only restored page in these configurations is the first one.
    times = {int(r["time_ns"]) for r in memory}
    expected = {}
    for item in leases:
        i, p = int(item["id"]), int(item["p"])
        src = rows[i]
        arrive, publish, reserve, leave = (int(item[k]) for k in ("admit_ns","select_ns","reserve_ns","unlock_ns"))
        n = (src["p"]+15)//16
        eq(f"source {i} acquired", int(item["acquired_pages"]), n)
        starts = int(admissions[i]["reused_pages"]) if admissions else 0
        if admissions:
            eq(f"source {i} admit", int(admissions[i]["time_ns"]), arrive)
        keys = src["keys"]
        skip = 0
        if i in reservations:
            reservation = reservations[i]
            eq(f"source {i} reserve",int(reservation["time_ns"]),reserve)
            skip = int(reservation["hit_pages"])
            skip += int(reservation["restored_pages"])
            eq(f"source {i} transfer",int(item["pd_pages"]),n-skip)
        eq(f"source {i} unlock pages",int(item["unlock_pages"]),n-skip)
        for t in times:
            if not arrive <= t < leave:
                continue
            held = expected.setdefault((p,t),set())
            for k in range(skip if 0 <= reserve <= t else 0,n):
                if k < len(keys) and (k < starts or 0 <= publish <= t):
                    held.add(("shared", tuple(keys[:k+1])))
                else:
                    held.add(("writer",i,k))
    for r in memory:
        if r["stage"]=="P":
            key = (int(r["worker"]),int(r["time_ns"]))
            eq(f"P pinned worker/tick {key}",int(r["used"]),len(expected.get(key,())))


def verify(case, cfg, expected, folder):
    identities = read(folder, "identity")
    rows = cfg["requests"]
    actual = [(int(x["dispatch_id"]), rows[int(x["id"])]["id"], int(x["attempt"])) for x in identities]
    eq("dispatch identities", actual, [(i,x[0],x[1]) for i,x in enumerate(expected)])
    complete, stopped = read(folder,"requests"), read(folder,"cancelled")
    eq("physical terminals", sorted(int(x["id"]) for x in complete+stopped), list(range(len(expected))))
    eq("cancelled IDs",sorted(int(x["id"]) for x in stopped),[i for i,x in enumerate(expected) if x[-1]])
    by_id = {int(x["id"]):x for x in complete+stopped}
    grants = defaultdict(list)
    paid = defaultdict(int)
    for x in read(folder,"grants"):
        grants[int(x["id"]),int(x["stage"])].append((int(x["past"]),int(x["tokens"])))
    for x in read(folder,"commands"):
        if x["kind"] == "0":
            paid[int(x["id"])] += int(x["bytes"])
    reserved = read(folder,"reservations")
    eq("D owners",sorted(int(x["id"]) for x in reserved),[i for i,x in enumerate(expected) if x[3]>=0])
    reserve = {int(x["id"]):x for x in reserved}
    leases = read(folder,"source")
    eq("P releases", sorted(int(x["id"]) for x in leases),list(range(len(expected))))
    published = [int(x["id"]) for x in read(folder,"events") if x["event"]=="publish"]
    eq("D publications", sorted(published), [i for i,x in enumerate(expected) if x[3]>=0 and not x[-1]])
    cache = read(folder,"prefill_cache") if cfg.get("prefill_cache") else []
    admit = {int(x["id"]):x for x in cache if x["event"] == "admit"}
    shared = batch_shares(case, folder) if cfg.get("prefill_coalesce") else defaultdict(int)
    totals = dict(p_tokens=0, p_hits=0, d_hits=0, pd_bytes=0)
    if cfg.get("prefill_coalesce"):
        totals["batch_pages"] = sum(shared.values())
    for i,(name, attempt, p, d, work, first, end, dhit, cancel) in enumerate(expected):
        prompt = rows[int(identities[i]["id"])]["p"]
        who = f"{name}/{attempt}"
        record = by_id[i]
        eq(who+" placement", (int(record["p"]),int(record["d"])),(p,d))
        pg = grants[i,0]
        eq(who+" P tokens",sum(n for _,n in pg),work)
        offset = 0 if case=="B07-cancel" and i==0 else prompt-work
        hits = offset//16-shared[i]
        for past,n in pg:
            eq(who+" P cursor",past,offset)
            offset += n
        if cfg.get("prefill_cache"):
            eq(who+" P hit",int(admit[i]["reused_pages"]),hits)
            eq(who+" batch pages",int(admit[i].get("batch_pages",0)),shared[i])
        if d>=0:
            eq(who+" D hit", int(reserve[i]["hit_pages"]),dhit)
            restore = int(case.startswith("R14-2-") and i==2)
            eq(who+" restored pages", int(reserve[i]["restored_pages"]),restore)
            eq(who+" transfer bytes", paid[i],4*((prompt+15)//16-dhit-restore))
        else:
            eq(who+" no PD",paid[i],0)
        eq(who+" D tokens",sum(n for _,n in grants[i,1]),int(d>=0 and not cancel))
        eq(who+" first token",int(record["first_ns"]),first)
        eq(who+" terminal",int(record["released_ns" if cancel else "finish_ns"]),end)
        totals["p_tokens"] += work
        totals["p_hits"] += hits
        totals["d_hits"] += dhit
        totals["pd_bytes"] += paid[i]
    memory = read(folder,"resources")
    check_sources([rows[int(x["id"])] for x in identities],leases,reserve,admit,memory)
    source = {int(x["time_ns"]):int(x["used"]) for x in memory if x["stage"]=="P" and x["worker"]=="0"}
    if case=="B01":
        eq("physical pages",[(t,source[t]) for t in (0,18,34)],[(0,4),(18,3),(34,0)])
    if case in ("R05-read","R10-cancel"):
        eq("in-flight references", [(t,source[t]) for t in (17,18,19,47,49)], [(17,2),(18,3),(19,3),(47,2),(49,0)])
    if case.startswith("R12"):
        eq("second-hop unlock", int(by_id[1]["admit_ns"]),35)
        eq("hop charge",sum(float(r["bytes"]) for r in read(folder,"slices")),2*totals["pd_bytes"])
    if case=="R06-held":
        eq("no early P reuse",int(by_id[1]["admit_ns"]),25)
    if case in ("R04-prefix2","R04-prefix3"):
        hint = [int(x["affinity_pages"]) for x in read(folder,"visible") if x["dispatch_id"]=="3" and x["p"]=="0"]
        eq("history",hint,[1])
        eq("evictions before C",sum(int(x["evicted_pages"]) for x in cache if int(x["time_ns"])<40),
           int(case=="R04-prefix2"))
    if case.startswith("R07"):
        snapshot = [int(x["resident_pages"]) for x in read(folder,"resident") if x["dispatch_id"]=="2"]
        eq("visible prefix",snapshot,[0 if case=="R07-2-22" else 1,0])
        eq("actual prefix",int(admit[2]["reused_pages"]),int(case=="R07-3-22"))
    if case.startswith("V01-"):
        eq("same-tick view",[int(r["resident_pages"]) for r in read(folder,"resident")
                             if r["dispatch_id"]=="2"],[int(case=="V01-16"),0])
        eq("same-tick sequence",[(int(r["owner_dispatch_id"]),int(r["present"]))
                                  for r in read(folder,"resident_events") if r["time_ns"]=="16"],
           [(0,1),(0,0)])
    if case=="V02":
        eq("path across key boundary",[int(r["resident_pages"]) for r in read(folder,"resident")],
           [0,0,63,64,65,64])
        eq("last page physically present",int(admit[3]["lookup_pages"]),65)
    if case.startswith("R11-view-"):
        eq("root visibility",int(read(folder,"resident")[-1]["resident_pages"]),
           2 if case=="R11-view-restored" else 0)
        removed = [(int(x["time_ns"]),int(x["owner_dispatch_id"]),int(x["page_index"]))
                   for x in read(folder,"resident_events") if x["present"]=="0" and int(x["time_ns"])<100]
        eq("root removed, suffix retained",removed,[(60,0,0)])
    if case.startswith("R09"):
        users = read(folder,"logical")
        eq("logical rows", [x["id"] for x in users],["R","S"])
        eq("outcomes", [(x["result"],x["passed"]) for x in users],
           [("success","1"),("success","1")] if case=="R09-on" else [("model_timeout","0"),("skipped","0")])
    last = {}
    for row in memory:
        last[row["stage"],row["worker"]] = int(row["used"])
    eq("final pinned pages", sum(last.values()), 0)
    summary = json.loads((folder/"summary.json").read_bytes())
    eq("D total",summary["hit_pages"],totals["d_hits"])
    host = 0
    if case.startswith("R14-"):
        short = rows[2]["p"]==16
        restored = cfg["host_pages"]==2
        usage = [sum(int(x["bytes"]) for x in read(folder,"commands") if x["kind"]==kind)
                 for kind in ("1","2")]
        eq("write and read bytes",usage,[8,4 if restored else 0])
        host = sum(usage)
        totals["host_bytes"] = host
        last_source = next(x for x in leases if x["id"]=="2")
        eq("host and PD timing",tuple(int(last_source[k]) for k in ("reserve_ns","unlock_ns")),
           (90,90) if short else (75,83))
    if case.startswith("R16-"):
        eq("private publications",read(folder,"resident_events"),[])
        eq("private visibility",[int(x["resident_pages"]) for x in read(folder,"resident")],[0]*len(expected))
    eq("bytes",summary["dma_bytes"],totals["pd_bytes"]+host)
    if cfg.get("prefill_cache"):
        eq("P total",summary["prefill_tokens"],totals["p_tokens"])
        eq("P hits",summary["prefill_reused_pages"],totals["p_hits"])
    if cfg.get("prefill_coalesce"):
        eq("batch total",summary["prefill_batch_pages"],totals["batch_pages"])
    return totals


def main():
    cases = {name:(cfg,expected) for name,cfg,expected in catalog()}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case",choices=cases,action="append",help="repeat to select cases")
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--implementation",choices=("plain","fast"),default="plain")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--servefold",type=Path)
    mode.add_argument("--emit",action="store_true",help="export inputs without running the CLI")
    mode.add_argument("--inspect",type=Path,help="read a previous run without executing the CLI")
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    report = []
    for name in dict.fromkeys(args.case or cases):
        cfg, expected = cases[name]
        target = args.out/(name+".json")
        target.write_text(json.dumps(cfg,indent=2)+"\n",encoding="utf8")
        if args.emit:
            continue
        record = dict(case=name,config=hashlib.sha256(target.read_bytes()).hexdigest())
        report.append(record)
        folder = (args.inspect or args.out)/name
        if args.servefold:
            proc = subprocess.run([args.servefold.resolve(),"live24","--implementation",args.implementation,
                                   "--config",target,"--out",folder],capture_output=True,text=True)
            if proc.returncode:
                record.update(status="error",difference=proc.stderr.strip(),code=proc.returncode)
                continue
        try:
            eq("configuration",json.loads((folder/"config.json").read_bytes()),cfg)
            receipt = json.loads((folder/"receipt24.json").read_bytes())
            record.update(version=receipt["version"],source=receipt["source"],native=receipt["native"])
            record.update(status="pass",**verify(name,cfg,expected,folder))
        except (ValueError, KeyError, FileNotFoundError) as exc:
            record.update(status="mismatch",difference=str(exc))
    if not args.emit:
        (args.out/"report.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf8")
        bad = [item["case"] for item in report if item["status"]!="pass"]
        print(json.dumps(dict(cases=len(report),failed=bad)))
        return int(bool(bad))


if __name__ == "__main__":
    raise SystemExit(main())
