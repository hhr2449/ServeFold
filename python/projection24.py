"""Project a full live24 rerun onto the compact or per-request CSV contract."""
import csv


def rows(root,name):
    path = root/(name+".csv")
    with path.open(encoding="ascii",newline="") as f:
        yield from csv.DictReader(f)


def optional(root,name):
    if (root/(name+".csv")).is_file():
        yield from rows(root,name)


def project(original,full,differences,mode):
    # Per-attempt memory. Read the larger per-grant, per-command and frame logs as streams.
    checked = {}
    lean = mode=="requests"

    def compare(name,expected):
        mismatches = 0
        count = 0
        for count,row in enumerate(rows(original,name),1):
            if count>len(expected):
                break
            reference = expected[count-1]
            for field,value in row.items():
                if value!=str(reference.get(field)):
                    if mismatches==0:
                        differences.append(f"{name}.csv row {count} {field}: {value} vs {reference.get(field)}")
                    mismatches += 1
        if count!=len(expected):
            differences.append(f"{name}.csv row count differs")
        elif not mismatches:
            checked[name+".csv"] = dict(projected_rows=count)

    dispatched=list(rows(full,"dispatch"))
    attempts=[]
    for d in dispatched:
        d.update(affinity_pages=0,resident_pages=-1)
        attempts.append(dict(dispatch_id=d["dispatch_id"],id=d["id"],attempt=d["attempt"],
                             p=d["actual_p"],d=-1,arrival_ns=d["arrival_ns"],admit_ns=-1,
                             select_ns=-1,reserve_ns=-1,start_ns=-1,received_ns=-1,
                             ready_ns=-1,decode_ns=-1,first_ns=-1,finish_ns=-1,cancel_ns=-1,
                             released_ns=-1,unlock_ns=-1,output=0,p_tokens=0,d_tokens=0,
                             p_rounds=0,d_rounds=0,lookup_pages=-1,reused_pages=0,batch_pages=0,
                             hit_pages=-1,active_hit_pages=-1,restored_pages=-1,pd_pages=-1))
    drain = dict(time_ns=0,frames=0,p_batches=0,d_batches=0,submitted=len(dispatched),
                 completed=0,cancelled=0,pd_bytes=0,write_bytes=0,read_bytes=0,migration_bytes=0,
                 migrated_hit_pages=0,prefill_evicted_pages=0,ack_wait_ns=0,source_wait_ns=0)
    for x in rows(full,"frames"):
        drain["time_ns"]=x["time_ns"]
        drain["frames"]+=1
    for x in rows(full,"batches"):
        drain["p_batches" if x["stage"]=="0" else "d_batches"]+=1
    for x in rows(full,"grants"):
        a = attempts[int(x["id"])]
        stage = "p" if x["stage"]=="0" else "d"
        a[stage+"_tokens"]+=int(x["tokens"])
        a[stage+"_rounds"]+=1
        if stage=="d" and a["decode_ns"]==-1:
            a["decode_ns"]=x["start_ns"]
    for name,key in (("requests","completed"),("cancelled","cancelled")):
        for x in rows(full,name):
            a=attempts[int(x["id"])]
            drain[key]+=1
            for field in ("d","first_ns","finish_ns","cancel_ns","released_ns","output"):
                if field in x:
                    a[field]=x[field]
    if not lean:
        compare("work",[dict(a,id=a["dispatch_id"]) for a in attempts])
        compare("drain",[drain])
        return checked

    for name,key in (("visible","affinity_pages"),("resident","resident_pages")):
        for x in optional(full,name):
            d=dispatched[int(x["dispatch_id"])]
            if x["p"]==d["actual_p"]:
                d[key]=x[key]
    compare("dispatch",dispatched)
    for x in rows(full,"source"):
        a=attempts[int(x["id"])]
        for field in ("admit_ns","select_ns","reserve_ns","unlock_ns","pd_pages"):
            a[field]=x[field]
    for x in rows(full,"events"):
        if x["event"]=="publish":
            attempts[int(x["id"])]["ready_ns"]=x["time_ns"]
    for x in optional(full,"prefill_cache"):
        if x["event"]=="admit":
            a=attempts[int(x["id"])]
            for field in ("lookup_pages","reused_pages","batch_pages"):
                if field in x:
                    a[field]=x[field]
            drain["prefill_evicted_pages"]+=int(x["evicted_pages"])
    for x in rows(full,"reservations"):
        a=attempts[int(x["id"])]
        for field in ("hit_pages","active_hit_pages","restored_pages"):
            a[field]=x[field]
    for x in rows(full,"commands"):
        key=("pd_bytes","write_bytes","read_bytes","migration_bytes")[int(x["kind"])]
        drain[key]+=int(x["bytes"])
        if x["kind"] in ("0","2"):
            a=attempts[int(x["id"])]
            start=int(x["start_ns"])
            if a["start_ns"]<0 or start<a["start_ns"]:
                a["start_ns"]=start
            a["received_ns"]=max(a["received_ns"],int(x["end_ns"]))
    drain["migrated_hit_pages"]=sum(int(x["pages"]) for x in rows(full,"origins") if x["kind"]=="3")
    drain["ack_wait_ns"]=sum(int(x["ack_ns"])-int(x["received_ns"]) for x in optional(full,"acknowledged"))
    drain["source_wait_ns"]=sum(int(x["unlock_ns"])-int(x["ack_ns"]) for x in optional(full,"source_ack"))
    for a in attempts:
        if a["start_ns"]<0 and int(a["pd_pages"])==0 and int(a["restored_pages"])==0:
            a["start_ns"]=a["reserve_ns"]
        a["p_end_ns"]=a["finish_ns"] if int(a["d"])<0 else a["select_ns"]
    compare("attempts",attempts)
    compare("drain",[drain])
    return checked
