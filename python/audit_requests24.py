"""Reconstruct per-attempt records from a full live24 run before comparison."""
import argparse
from collections import Counter
import csv
import heapq
import json
from pathlib import Path


def records(root,table):
    path=root/(table+".csv")
    before=csv.field_size_limit()
    try:
        if table=="logical":
            csv.field_size_limit(max(before,path.stat().st_size))
        with path.open(encoding="utf8",newline="") as f:
            yield from csv.DictReader(f)
    finally:
        if table=="logical":
            csv.field_size_limit(before)


def indexed(root,table,key="id"):
    return {int(r[key]):r for r in records(root,table)}


def data(root,file):
    return json.loads((root/(file+".json")).read_bytes())


def equal(label,actual,expected):
    if actual!=expected:
        raise ValueError(f"{label}: expected {expected!r}, received {actual!r}")


def project(full):
    cfg=data(full,"config")
    equal("full receipt",cfg.get("observability","full"),"full")
    users=indexed(full,"identity","dispatch_id")
    choices=indexed(full,"dispatch","dispatch_id")
    sources=indexed(full,"source")
    bookings=indexed(full,"reservations")
    stopped=indexed(full,"cancelled")
    final=indexed(full,"requests")
    equal("physical terminals",sorted([*final,*stopped]),list(range(len(users))))
    final.update(stopped)
    equal("dispatches",list(choices),list(range(len(users))))
    equal("leases",sorted(sources),list(range(len(users))))
    cache={}
    if cfg.get("prefill_cache"):
        cache={int(x["id"]):x for x in records(full,"prefill_cache") if x["event"]=="admit"}
    ready={int(x["id"]):int(x["time_ns"]) for x in records(full,"events") if x["event"]=="publish"}
    work,rounds=Counter(),Counter()
    first_d={}
    for grant in records(full,"grants"):
        i,s=int(grant["id"]),int(grant["stage"])
        work[i,s]+=int(grant["tokens"])
        rounds[i,s]+=1
        if s==1:
            first_d.setdefault(i,int(grant["start_ns"]))
    earliest,received={},{}
    paid=Counter()
    for cmd in records(full,"commands"):
        i,s=int(cmd["id"]),int(cmd["kind"])
        paid[s]+=int(cmd["bytes"])
        if s in (0,2):
            t=int(cmd["start_ns"])
            earliest[i]=min(earliest.get(i,t),t)
            received[i]=max(received.get(i,-1),int(cmd["end_ns"]))
    result=[]
    for i in range(len(users)):
        a,src,t=choices[i],sources[i],final[i]
        eqid=(int(users[i]["id"]),int(users[i]["attempt"]))
        equal(f"dispatch {i}",(int(a["id"]),int(a["attempt"])),eqid)
        p,d=int(src["p"]),int(src["d"])
        equal(f"terminal {i}",(int(t["p"]),int(t["d"])),(p,d))
        lookup,book=cache.get(i,{}),bookings.get(i,{})
        finish=int(t.get("finish_ns",-1))
        selected=int(src["select_ns"])
        # A local D hit starts at reservation. It has no receive command.
        local=book and int(book["pd_pages"])==int(book["restored_pages"])==0
        start=int(book["time_ns"]) if local else earliest.get(i,-1)
        if i not in stopped:
            for key,expected in [("arrival_ns",int(a["arrival_ns"])),("admit_ns",int(src["admit_ns"])),
                                 ("reserve_ns",int(src["reserve_ns"])),("start_ns",start),
                                 ("ready_ns",ready.get(i,-1)),("decode_ns",first_d.get(i,-1))]:
                equal(f"full requests[{i}].{key}",int(t[key]),expected)
        result.append(dict(
            dispatch_id=i,id=eqid[0],attempt=eqid[1],p=p,d=d,arrival_ns=int(a["arrival_ns"]),
            admit_ns=int(src["admit_ns"]),p_end_ns=selected if d>=0 else finish,select_ns=selected,
            reserve_ns=int(src["reserve_ns"]),start_ns=start,received_ns=received.get(i,-1),
            ready_ns=ready.get(i,-1),decode_ns=first_d.get(i,-1),first_ns=int(t["first_ns"]),finish_ns=finish,
            cancel_ns=int(t.get("cancel_ns",-1)),released_ns=int(t.get("released_ns",-1)),
            unlock_ns=int(src["unlock_ns"]),output=int(t["output"]),p_tokens=work[i,0],d_tokens=work[i,1],
            p_rounds=rounds[i,0],d_rounds=rounds[i,1],lookup_pages=int(lookup.get("lookup_pages",-1)),
            reused_pages=int(lookup.get("reused_pages",0)),batch_pages=int(lookup.get("batch_pages",0)),
            hit_pages=int(book.get("hit_pages",-1)),active_hit_pages=int(book.get("active_hit_pages",-1)),
            restored_pages=int(book.get("restored_pages",-1)),pd_pages=int(book.get("pd_pages",-1))))
    frames=0
    for r in records(full,"frames"):
        frames+=1
        end=int(r["time_ns"])
    counts=Counter(int(r["stage"]) for r in records(full,"batches"))
    ack=hold=evicted=0
    if cfg.get("d_reservation") in ("step","poll"):
        ack=sum(int(r["ack_ns"])-int(r["received_ns"]) for r in records(full,"acknowledged"))
    if cfg.get("p_release")=="step":
        hold=sum(int(r["unlock_ns"])-int(r["ack_ns"]) for r in records(full,"source_ack"))
    if cfg.get("prefill_cache"):
        evicted=sum(int(r["evicted_pages"]) for r in records(full,"prefill_cache"))
    migrated=sum(int(r["pages"]) for r in records(full,"origins") if r["kind"]=="3")
    drain=dict(time_ns=end,frames=frames,p_batches=counts[0],d_batches=counts[1],submitted=len(users),
               completed=len(users)-len(stopped),cancelled=len(stopped),pd_bytes=paid[0],write_bytes=paid[1],
               read_bytes=paid[2],migration_bytes=paid[3],migrated_hit_pages=migrated,
               prefill_evicted_pages=evicted,ack_wait_ns=ack,source_wait_ns=hold)
    dispatch=[]
    affinity={(r["dispatch_id"],r["p"]):r["affinity_pages"] for r in records(full,"visible")}
    resident={}
    if cfg.get("route")=="resident":
        resident={(r["dispatch_id"],r["p"]):r["resident_pages"] for r in records(full,"resident")}
    for row in choices.values():
        key=row["dispatch_id"],row["actual_p"]
        dispatch.append(dict(row,affinity_pages=affinity[key],resident_pages=resident.get(key,"-1")))
    return dict(attempts=result,drain=[drain],dispatch=dispatch)


def queue_order(full,cfg,attempts):
    """Check the relative order of actual first grants on each width-one decoder."""
    policy=cfg.get("d_order","ready")
    booked={int(r["id"]):i for i,r in enumerate(records(full,"reservations"))}
    published={int(r["id"]):i for i,r in enumerate(records(full,"events")) if r["event"]=="publish"}
    per_d={}
    for row in attempts:
        d=row["d"]
        if row["decode_ns"]<0 or cfg["d"][d][1]!=1:
            continue
        i=row["dispatch_id"]
        priority={"reserve":booked[i],"arrival":row["arrival_ns"],"ready":published[i]}[policy]
        per_d.setdefault(d,[]).append((row["ready_ns"],priority,i,row["decode_ns"]))
    checked=contested=0
    for d,rows in per_d.items():
        waiting=[]
        pending=iter(sorted(rows))
        item=next(pending,None)
        for _,_,i,start in sorted(rows,key=lambda x:x[3]):
            while item and item[0]<=start:
                heapq.heappush(waiting,(item[1],item[2]))
                item=next(pending,None)
            if not waiting:
                raise ValueError(f"D{d} dispatch {i} unready at {start}")
            checked+=1
            contested+=len(waiting)>1
            equal(f"D{d} {policy} at {start}",i,heapq.heappop(waiting)[1])
    return dict(policy=policy,first_grants=checked,contested=contested)


def compare(full,small,projection):
    left=data(full,"config")
    right=data(small,"config")
    equal("observability",right.get("observability"),"requests")
    for cfg in (left,right):
        cfg.pop("audit",None)
        cfg.pop("observability",None)
    equal("identical workload",left==right,True)
    lrec,rrec=data(full,"receipt24"),data(small,"receipt24")
    for key in ("version","source"):
        equal("same build "+key,lrec[key],rrec[key])
    if lrec["implementation"]==rrec["implementation"]:
        equal("same executable",lrec["native"],rrec["native"])
    for table,expected in projection.items():
        rows=list(records(small,table))
        equal(table+" count",len(rows),len(expected))
        for i,(row,fields) in enumerate(zip(rows,expected)):
            for k,v in fields.items():
                value=int(row[k]) if isinstance(v,int) else row[k]
                equal(f"{table}[{i}].{k}",value,v)
    common=["logical","tools","models","nodes"]
    for label in ("lags","charges","inflight"):
        equal("presence of "+label,(full/(label+".csv")).exists(),(small/(label+".csv")).exists())
        if (full/(label+".csv")).exists():
            common.append(label)
    for table in common:
        equal("same "+table,list(records(full,table))==list(records(small,table)),True)
    a,b=data(full,"summary"),data(small,"summary")
    if left.get("inflight_kv","wait")=="repeat":
        merged=Counter()
        for event in records(full,"events"):
            if event["event"]=="merge":
                i=int(event["id"])
                row=projection["attempts"][i]
                equal("merge at D publication",int(event["time_ns"]),row["ready_ns"])
                merged[i]+=int(event["value"])
                if not 0<merged[i]<=row["pd_pages"]:
                    raise ValueError(f"merge volume outside received pages at dispatch {i}")
        equal("D merged pages",a["merged_pages"],sum(merged.values()))
        equal("repeat receipt",list(records(full,"inflight")),
              [dict(policy="repeat",host_pages="0",merged_pages=str(sum(merged.values())))])
    skip={"config_sha256","observability","audit"}
    for field in sorted((a.keys()|b.keys())-skip):
        equal("summary."+field,a[field],b[field])
    return dict(attempts=len(projection["attempts"]),users=a["logical"],passes=a["passed"],shared=common,
                end=a["drain_ns"],source=lrec["source"],
                modes=[lrec["implementation"],rrec["implementation"]],
                width_one=queue_order(full,left,projection["attempts"]))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--full",required=True,type=Path)
    p.add_argument("--requests",type=Path)
    p.add_argument("--export",type=Path,help="save projected tables to a new JSON file")
    args=p.parse_args()
    if not (args.export or args.requests):
        p.error("use --requests or --export")
    projected=project(args.full)
    if args.export:
        with args.export.open("x",encoding="utf8") as f:
            json.dump(projected,f,indent=2,ensure_ascii=False)
            f.write("\n")
    if args.requests:
        print(json.dumps(compare(args.full,args.requests,projected),indent=2))


if __name__=="__main__":
    main()
