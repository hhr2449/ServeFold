"""Audit synchronous single-rank n-gram verification. Raw acceptance and visible delivery differ."""
from pathlib import Path
import argparse,json,hashlib
from timing22 import read

def audit(w,case):
    rows=case["rows"];cap=w["pages"]
    if cap!=case["pages"]:raise ValueError("page limit")
    held={};tokens=[[] for _ in rows];ticks=[[] for _ in rows];trace=[]
    end=w["base"]
    for j,f in enumerate(w["frames"]):
        if f["index"]!=j or not end<=f["start"]<f["end"]:raise ValueError("step clock")
        if cap-f["free"]!=sum(map(len,held.values())):raise ValueError("entry pages")
        for i in f["victims"]:held.pop(i,None)
        for r in f["grants"]:held[r["id"]]=r["held"]
        if cap-f["free_dispatch"]!=sum(len(v) for v in held.values()):raise ValueError("dispatch pages or shared prefix")
        for r in f["grants"]:
            i=r["id"];pre=len(tokens[i]);prompt=len(rows[i]["ids"])
            raw=r["raw"];sent=r["emitted"];draft=r["draft"]
            good=max(len(raw)-1,0)
            if not (r["out_before"]==pre and r["out_after"]==pre+len(sent) and r["paid_cursor"]==r["start"]+r["width"]):
                raise ValueError("grant or output accounting")
            if not (good<=len(draft) and raw[:good]==draft[:good] and raw[:rows[i]["n"]-pre]==sent):
                raise ValueError("prefix acceptance or cap mismatch")
            reject=len(draft)-good
            if r["paid_cursor"]-reject!=r["cursor"]:raise ValueError("cursor rollback")
            if draft and not raw:raise ValueError("no sampled verification output")
            bonus=int(bool(draft) and not reject)
            correction=int(reject>0)
            tokens[i]+=sent;ticks[i].extend([f["end"]]*len(sent))
            if r["finished"]:del held[i]
            else:held[i]=r["retained"]
            trace.append(dict(step=j,id=i,submitted=f["submitted"],position=r["start"],paid_positions=r["width"],
                  before=pre,draft=len(draft),accepted_raw=good,rejected=reject,bonus_raw=bonus,
                  corrected_raw=correction,ordinary=int(not draft and bool(raw)),trimmed=len(raw)-len(sent),
                  accepted_sent=min(good,len(sent)),bonus_sent=int(bonus and len(sent)>good),
                  correction_sent=int(correction and len(sent)>good),sent=len(sent),cursor=r["cursor"],
                  kept=len(r["retained"]),extra_pages=max(0,len(r["retained"])-(r["cursor"]+15)//16),
                  dispatch=len(r["held"]),finish=r["finished"],free_dispatch=f["free_dispatch"],free_end=f["free_end"],
                  start_ns=f["start"]-w["base"],end_ns=f["end"]-w["base"],step_ns=f["end"]-f["start"],
                  charge_ns=f["end"]-end,observe_ns=f["observe_ns"],prompt=prompt))
        if cap-f["free_end"]!=sum(map(len,held.values())):raise ValueError("final page inventory")
        end=f["end"]
    if held or tokens!=w["outputs"] or ticks!=w["times"] or [len(x) for x in tokens]!=[r["n"] for r in rows]:
        raise ValueError("delivery mismatch")
    return trace

def load(src,config):
    d=read(src);tasks=json.loads(config.read_text())
    if d["done"]["input"]!=hashlib.sha256(config.read_bytes()).hexdigest():raise ValueError("unmatched workload")
    for w in tasks["widths"]:
        m=d["meta"+str(w)]
        if not m["uuid_match"] or m["sampled"]!=1 or m["width"]!=w or m["alias"]!=d["done"]["alias"]:
            raise ValueError("device/config mismatch")
    return tasks,d

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive",type=Path);p.add_argument("tasks",type=Path);p.add_argument("name");p.add_argument("--out",type=Path)
    a=p.parse_args(argv)
    tasks,d=load(a.archive,a.tasks)
    r=audit(d[a.name],tasks["cases"][a.name.rsplit("-w",1)[0]])
    if a.out:
        with a.out.open("x") as f:json.dump(r,f)
    print(json.dumps({k:sum(x[k] for x in r) for k in ("paid_positions","draft","accepted_raw",
             "rejected","bonus_raw","corrected_raw","trimmed","accepted_sent","bonus_sent","correction_sent","sent")}))
    return 0
if __name__=="__main__":raise SystemExit(cli(__import__("sys").argv[1:]))
