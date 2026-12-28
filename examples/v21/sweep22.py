"""Use a single native baseline for interventions at different dispatches."""
from argparse import ArgumentParser
from hashlib import sha256
from itertools import zip_longest
from pathlib import Path
import csv
import io
import json
import os
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import study
from runstate import driver,seal

MODES=("cold","warm","copy","share","deep","reuse")
DIFF=("decisions","resources","reservations","commands","moves","slices","timeline","steps",
      "verification","tools","responses","slo","generation","lookup","cancelled","nodes",
      "switches","drafts","committed","lags")
CHUNK=1<<18


def package():
    version=study.read_json(study.ROOT/"C22.json")
    binary=study.digest(study.BINARY)
    if version["artifacts"]["bin/"+study.BINARY.name]!=binary:
        raise ValueError("native executable changed")
    return dict(package_id=version["package_id"],binary=binary,source=seal(driver(study)))


def evidence(out):
    return {p.relative_to(out).as_posix():study.digest(p)
            for p in sorted(out.rglob("*")) if p.is_file() and p!=out/"receipt.json"}


def commit(out,data):
    data["files"]=evidence(out)
    data["snapshot_sha256"]=seal(data)
    with (out/"receipt.partial").open("x",encoding="utf8") as f:
        json.dump(data,f,indent=2)
    (out/"receipt.partial").rename(out/"receipt.json")


def read(out):
    r=study.read_json(out/"receipt.json")
    digest=r.pop("snapshot_sha256")
    if digest!=seal(r) or r["release"]!=package() or r["files"]!=evidence(out):
        raise ValueError("changed sweep receipt, files or installed program")
    return dict(r,snapshot_sha256=digest)


def run(config,cell,plan,mode,out):
    if out.resolve().is_relative_to(study.ROOT):
        raise ValueError("use an external output directory")
    release=package()
    out.mkdir()
    cases,_,_=study.freeze(study.read_json(config),config.parent,out)
    (out/"plan.txt").write_bytes(plan.read_bytes())
    job=cases[cell]
    command=[str(study.BINARY),*study.command(job),"--sweep","plan.txt",mode,"--out","native"]
    inputs={p.name:study.digest(p) for p in (out/"inputs").iterdir()}
    task=dict(cell=cell,study=study.digest(out/"study.json"),inputs=inputs,plan=study.digest(out/"plan.txt"))
    study.dump(out/"command.json",command)
    with (out/"result.csv").open("xb") as stdout,(out/"error.log").open("xb") as stderr:
        if sys.platform.startswith("linux"):
            import resource
            prior=resource.getrusage(resource.RUSAGE_CHILDREN)
        start=time.perf_counter_ns()
        subprocess.run(command,cwd=out,stdout=stdout,stderr=stderr,check=True,
                       env=dict(os.environ,OMP_NUM_THREADS="1"))
        native=dict(wall_ns=time.perf_counter_ns()-start)
        if sys.platform.startswith("linux"):
            now=resource.getrusage(resource.RUSAGE_CHILDREN)
            native.update(cpu_ns=round(1e9*((now.ru_utime-prior.ru_utime)+(now.ru_stime-prior.ru_stime))),
                          children_peak_kib=now.ru_maxrss)
    if task["study"]!=study.digest(out/"study.json") or task["plan"]!=study.digest(out/"plan.txt") or any(
            study.digest(out/"inputs"/name)!=value for name,value in inputs.items()):
        raise ValueError("inputs changed during native execution")
    record=dict(release=release,task=task,mode=mode,native=native)
    commit(out,record)
    result=dict(mode=mode,snapshot=record["snapshot_sha256"],native=native)
    if mode=="reuse":
        result["proof"]=list(study.rows(out/"native","proof"))
    return result


class Sweep:
    def __init__(self,out,record):
        self.out=out
        self.root=out/"native"
        self.record=record
        self.spec=study.read_json(out/"study.json")
        self.cell=record["task"]["cell"]
        self.cuts=list(study.rows(self.root,"sweep"))
        plan=[]
        for line in (out/"plan.txt").read_text().splitlines():
            i,attempt,*action=line.split()
            target,rule=(-1,action[1]) if action[0]=="width" else (int(action[0]),"")
            plan.append((int(i),int(attempt),target,rule))
        if plan!=[(int(r["id"]),int(r["attempt"]),int(r["target_p"]),r.get("rule","")) for r in self.cuts]:
            raise ValueError("plan and native cuts differ")
        self.ranges={}
        for r in study.rows(self.root,"ranges"):
            name=r["file"]
            index=self.ranges.setdefault(r["arm"],{})
            size=int(r["bytes"])
            if Path(name).name!=name or name in index or not 0<=size<=(self.root/"base"/name).stat().st_size:
                raise ValueError("bad shared range")
            index[name]=size
        self.arms=["base",*[r["arm"] for r in self.cuts]]
        if self.arms[1:]!=[str(i) for i in range(1,len(plan)+1)]:
            raise ValueError("bad arm order")
        self.names={a:{p.name for p in (self.root/a).iterdir()}|set(self.ranges.get(a,{})) for a in self.arms}

    def blocks(self,arm,name):
        if name not in self.names[arm]:
            raise KeyError((arm,name))
        n=self.ranges.get(arm,{}).get(name,0)
        if n:
            with (self.root/"base"/name).open("rb") as f:
                while n:
                    data=f.read(min(CHUNK,n))
                    if not data:
                        raise ValueError("short prefix")
                    n-=len(data)
                    yield data
        path=self.root/arm/name
        if path.is_file():
            with path.open("rb") as f:
                while data:=f.read(CHUNK):
                    yield data

    def rows(self,arm,name):
        return csv.DictReader(io.StringIO(b"".join(self.blocks(arm,name+".csv")).decode()))

    def first(self,arm,table):
        name=table+".csv"
        if name not in self.names[arm] and name not in self.names["base"]:
            return None
        start=self.ranges.get(arm,{}).get(name,0)
        if name in self.ranges.get(arm,{}) and not (self.root/arm/name).exists():
            if start!=(self.root/"base"/name).stat().st_size:
                raise ValueError("missing suffix for partial baseline range")
            return None
        with (self.root/"base"/name).open("rb") as base,(self.root/arm/name).open("rb") as after:
            base.seek(start)
            offset=start
            while True:
                x,y=base.read(CHUNK),after.read(CHUNK)
                if x!=y:
                    offset+=next(i for i,(l,r) in enumerate(zip_longest(x,y)) if l!=r)
                    break
                if not x:
                    return None
                offset+=len(x)
            base.seek(max(0,offset-512))
            before=base.read(min(512,offset))
            anchor=offset-len(before.rsplit(b"\n",1)[-1])
            base.seek(anchor)
            after.seek(max(0,anchor-start))
            return dict(byte=offset,base=base.readline(512).decode().strip(),
                        changed=after.readline(512).decode().strip())

    def summary(self,arm):
        slo=list(self.rows(arm,"slo"))
        flow,=self.rows(arm,"flow_summary")
        charge=None
        if self.spec["rates"] is not None:
            rates=self.spec["rates"][self.cell]
            alloc=list(self.rows(arm,"allocation"))
            if not alloc or {r["stage"]+r["worker"] for r in alloc}!=set(rates):
                raise ValueError("rates do not cover allocation")
            charge=sum(int(r["card_ns"])*rates[r["stage"]+r["worker"]] for r in alloc)
        return dict(drained_ns=int(flow["drained_ns"]),cost_nano=charge,
                    joint_ok=sum(int(r["joint_ok"]) for r in slo),objectives=len(slo))

    def impact(self,arm):
        if arm not in self.arms[1:]:
            raise ValueError("choose a numbered intervention arm")
        cut=self.cuts[int(arm)-1]
        key=("id","attempt","dispatch_id")
        def at(label):
            x,=[r for r in self.rows(label,"decisions") if all(r[k]==cut[k] for k in key)]
            if x["send_ns"]!=cut["at_ns"]:
                raise ValueError("wrong cut timestamp")
            return x
        base,changed=at("base"),at(arm)
        # unfinished_before samples the *assigned* worker, which can legitimately change.
        active=changed["actual_instance"]!=base["actual_instance"]
        pending={k:cut[k] for k in (*key,"at_ns","target_p")}
        if cut.get("rule"):
            event,=self.rows(arm,"switches")
            if (changed!=base or list(self.rows("base","switches")) or
                (event["dispatch_id"],event["time_ns"],event["chosen"])!=
                (cut["dispatch_id"],cut["at_ns"],cut["rule"])):
                raise ValueError("width intervention changed its pending placement")
            pending.pop("target_p")
            pending.update(width=event["chosen"],previous=event["previous"])
            active=event["chosen"]!=event["previous"]
        elif (changed["actual_instance"]!=cut["target_p"] or changed["action"]!="override" or
            any(changed[k]!=base[k] for k in ("sample_ns","proposed_instance","visible_prefix_pages"))):
            raise ValueError("override not at the declared pending assignment")
        def nodes(label):
            return {r["id"]:(r["result"],r["end_ns"]) for r in self.rows(label,"nodes")}
        before,after=nodes("base"),nodes(arm)
        effects={i:[before.get(i),after.get(i)] for i in sorted(before.keys()|after.keys(),key=int)
                 if before.get(i)!=after.get(i)}
        return dict(pending=pending,proposal=base["actual_instance"],
                    assigned_load=[base["unfinished_before"],changed["unfinished_before"]],
                    sample_ns=base["sample_ns"],active=active,
                    base=self.summary("base"),changed=self.summary(arm),effects=effects,
                    first={t:d for t in DIFF if (d:=self.first(arm,t)) is not None})

    def restore(self,arm,dest):
        names=self.names[arm]
        dest.mkdir()
        for name in sorted(names):
            with (dest/name).open("xb") as f:
                f.writelines(self.blocks(arm,name))
        return dict(arm=arm,files=len(names))


def compare(a,b):
    if a.record["task"]!=b.record["task"] or a.record["release"]!=b.record["release"]:
        raise ValueError("comparison requires one package, input set, cell and ordered plan")
    if a.arms!=b.arms or a.names!=b.names:
        raise ValueError("different arm or logical file sets")
    if (a.out/"result.csv").read_bytes()!=(b.out/"result.csv").read_bytes():
        raise ValueError("native summary disagreement")
    files=size=0
    for arm in a.arms:
        for name in sorted(a.names[arm]):
            n=0
            right=iter(b.blocks(arm,name))
            rem=b""
            for buf in a.blocks(arm,name):
                if len(rem)<len(buf):
                    while len(rem)<len(buf) and (chunk:=next(right,None)):
                        rem+=chunk
                if buf!=rem[:len(buf)]:
                    idx=next(i for i,(u,v) in enumerate(zip_longest(buf,rem)) if u!=v)
                    raise ValueError(f"{arm}/{name} differs at byte {n+idx}")
                n+=len(buf)
                rem=rem[len(buf):]
            if rem or next(right,None):
                raise ValueError(f"{arm}/{name} differs at byte {n}")
            size+=n
            files+=1
    for arm in a.arms[1:]:
        if a.impact(arm)!=b.impact(arm):
            raise ValueError(f"arm {arm} first difference or effects disagree")
    return dict(arms=len(a.arms),matched_files=files,logical_bytes=size,
                snapshots=[s.record["snapshot_sha256"] for s in (a,b)])


def main(argv):
    p=ArgumentParser(description=__doc__)
    sub=p.add_subparsers(required=True,dest="action")
    launch=sub.add_parser("run",help="one baseline plus N interventions, one native process")
    launch.add_argument("config",type=Path)
    launch.add_argument("cell")
    launch.add_argument("plan",type=Path,help="ID ATTEMPT TARGET_P or ID ATTEMPT width RULE")
    launch.add_argument("mode",choices=MODES)
    for name in ("run","impact","report","compare","restore","generation"):
        cmd=launch if name=="run" else sub.add_parser(name)
        cmd.add_argument("out",type=Path)
        if name in ("impact","restore","generation"):
            cmd.add_argument("arm",help="1-based plan row"+(" or base" if name!="impact" else ""))
        if name=="restore": cmd.add_argument("dest",type=Path)
        if name=="compare": cmd.add_argument("control",type=Path)
    args=p.parse_args(argv)
    if args.action=="run":
        return run(args.config,args.cell,args.plan,args.mode,args.out)
    left=Sweep(args.out,read(args.out))
    if args.action=="generation":
        from w09audit22 import sweep_audit
        if args.arm not in left.arms:
            raise ValueError("unknown sweep arm")
        return sweep_audit(left,args.arm)
    if args.action=="report":
        return {a:left.impact(a) for a in left.arms[1:]}
    if args.action=="impact":
        return left.impact(args.arm)
    if args.action=="restore":
        return left.restore(args.arm,args.dest)
    return compare(left,Sweep(args.control,read(args.control)))


if __name__=="__main__":
    print(json.dumps(main(sys.argv[1:]),indent=2))
