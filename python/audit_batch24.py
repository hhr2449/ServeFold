"""Check retry identity, dependencies and accounting in an installed batch24 plan."""
import argparse
import copy
import csv
import json
from pathlib import Path



def plan():
    base=dict(schema="ServeFold.live24/1",route="resident",prefill_cache=True,
              source="H U05",p=[[4,1,0,1,64,64],[4,1,0,1,64,64]],d=[[8,1,3,0]],
              wire=dict(page_bytes=4,ns_per_page=4),slo=dict(ttft_ns=30,e2e_ns=39),
              requests=[
                  dict(id="R",p=17,d=2,keys=["a"],model_timeout_ns=20,retries=1,
                       tools=[dict(server=0,duration_ns=2)]),
                  dict(id="Z",p=2,d=1,floor_ns=27),
                  dict(id="K",p=1,d=1,parents=[dict(id="R",lag_ns=1)])])
    move=dict(override=dict(id="R",attempt=1,p=1))
    return dict(schema="ServeFold.batch24/1",base=base,candidates=[
        dict(name="warm"),dict(name="move",set=move),
        dict(name="fake",set=copy.deepcopy(move),freeze_from="warm",against="move"),
        dict(name="cold",set=dict(prefill_cache=False,route="least"),against="move")])


def read(folder,name):
    with (folder/(name+".csv")).open(encoding="utf8",newline="") as stream:
        return list(csv.DictReader(stream))


def load(path):
    return json.loads(path.read_bytes())


def eq(name,got,want):
    if got!=want:
        raise ValueError(f"{name}: expected {want!r}, got {got!r}")


def check_one(folder,label):
    arm=folder/"arms"/label
    cfg=load(arm/"config.json")
    hot=label in ("warm","after","minimal")
    fake=label=="fake"
    cold=label=="cold"
    summary=load(arm/"summary.json")
    present=hot or fake
    identities=read(arm,"identity")
    eq("logical and physical IDs",[(int(r["id"]),int(r["attempt"]),int(r["dispatch_id"])) for r in identities],
       [(0,0,0),(1,0,1),(0,1,2)]+([(2,0,3)] if present else []))
    eq("results",[(r["id"],r["result"],int(r["passed"])) for r in read(arm,"logical")],
       [("R","success" if hot else "model_timeout",int(hot)),("Z","success",1),
        ("K","success" if present else "skipped",int(present))])
    eq("workload",tuple(summary[k] for k in ("drain_ns","passed","dispatched","hit_pages","dma_bytes","tool_attempts")),
       (41 if hot else 52,1+int(hot)+int(present),3+int(present),1,12,int(hot)))
    eq("action",summary["override_applied"],label in ("move","fake"))
    receipts=sorted(read(arm,"requests"),key=lambda r:int(r["id"]))
    times=[tuple(int(r[k]) for k in ("arrival_ns","admit_ns","first_ns","finish_ns")) for r in receipts]
    eq("attempt timing",times,[(0,0,17,28),(27,27,29,29),(28,29,30,37) if hot else (28,28,45,52)]
       +([(40,40,41,41)] if present else []))
    retry=read(arm,"dispatch")[2]
    eq("retry placement",(int(retry["proposed_p"]),int(retry["actual_p"])),(int(cold),int(not hot)))
    eq("visible pressure",[(int(x["p"]),int(x["visible_load"])) for x in read(arm,"visible")
                          if x["dispatch_id"]=="2"],[(0,1),(1,0)])
    if not cold:
        eq("retry visible depth",[int(x["resident_pages"]) for x in read(arm,"resident") if x["dispatch_id"]=="2"],
           [1,0])
        eq("retry work",summary["prefill_tokens"],21 if hot else 36+int(present))
    if cfg.get("prefill_coalesce"):
        eq("no coalescing",read(arm,"batch_share"),[])
    r,z,k=read(arm,"logical")
    eq("final timing",(int(r["end_ns"]),int(k["arrival_ns"])),(39 if hot else 52,40 if present else -1))
    return dict(passed=summary["passed"],end=summary["drain_ns"],retry=times[2],child=int(k["arrival_ns"]))


def compare(folder):
    root=load(folder/"summary.json")
    arms=root["arms"]
    eq("warm and move arrivals",arms["move"]["changed_arrivals"],["K"])
    eq("warm and move decisions",arms["move"]["changed_slo"],["R","K"])
    eq("blocked child",arms["fake"]["frozen_barrier_misses"],["K"])
    missed=[(x["id"],x["frozen_barrier"]) for x in read(folder,"comparison")
              if x["name"]=="fake" and x["frozen_barrier"]!="on_time"]
    eq("frozen comparison",missed,[("K","blocked")])
    diff=arms["move"]["first_dispatch_difference"]
    eq("first change",tuple((r["id"],r["attempt"],r["dispatch_id"],r["actual_p"])
                               for r in (diff["reference"],diff["candidate"])),
       (("R",1,2,0),("R",1,2,1)))
    fake=arms["fake"]["first_dispatch_difference"]
    eq("missing original",fake["reference"],None)
    eq("extra frozen",fake["candidate"]["id"],"K")
    eq("missing release cause",fake["candidate"]["arrival_ns"],40)
    eq("changed proposal",arms["cold"]["first_dispatch_difference"]["candidate"]["proposed_p"],1)
    return {k:check_one(folder,k) for k in arms if arms[k]["status"]=="complete"}


def default_test(config,out,mode):
    import servefold
    payload=copy.deepcopy(config)
    actual=servefold.batch24(payload,out,implementation=mode)
    eq("caller input",payload,config)
    eq("SDK/disk",actual,load(out/"summary.json"))
    return compare(out)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    dest=p.add_mutually_exclusive_group(required=True)
    dest.add_argument("--emit",type=Path)
    dest.add_argument("--out",type=Path)
    dest.add_argument("--inspect",type=Path)
    p.add_argument("--implementation",choices=("plain","fast"),default="plain")
    a=p.parse_args()
    cfg=plan()
    if a.emit:
        with a.emit.open("x",encoding="utf8") as stream:
            json.dump(cfg,stream,indent=2)
            stream.write("\n")
        return
    report=compare(a.inspect) if a.inspect else default_test(cfg,a.out,a.implementation)
    print(json.dumps(report,indent=2))


if __name__=="__main__":
    main()
