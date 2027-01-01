"""Import host-timed PD service records. No online or shared-link labels are implied."""
import argparse
from bisect import bisect_left
from collections import defaultdict
import hashlib
import json
import re
from pathlib import Path
from statistics import median

STACK=dict(gpu="RTX 4090",devices=["122f09677f5a","7e3449a62c92"],tp=1,pp=1,p=1,d=1,
           engine="vllm",version="0.31.0",torch="2.13.0+cu130",dtype="bfloat16",model="Qwen3-8B",
           config="f7c4eadfbbf522470667b797a3c89be2524832d2d599797248dc304fff447c30",
           connector="ExampleConnector",transport="AF_UNIX",batch=1,budget=768,context=1024,
           async_scheduling=False,page=16,page_bytes=2359296,header=3168,usable_pages=288,
           suffix=2,outputs=4,first="D",scope="prepared")
FIELDS={"P":("prefill","tail","pack"),"remote":("transfer","verify","publish","register","first","decode","release"),
        "local":("first","decode","release")}
SCHEMA="ServeFold.pdprice24/1"

def digest(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def mismatch(expected,target):
    return sorted(k for k,v in expected.items() if type(target.get(k)) is not type(v) or target[k]!=v)

def valid_width(role,n):
    if type(n) is not int or n<1:return False
    if role=="local":return n<=STACK["budget"]
    return n%STACK["page"]==0 and n+STACK["suffix"]<=STACK["budget"]

def fit(samples):
    if samples["schema"]!="ServeFold.pdsamples24/1" or samples["unit"]!="ns":
        raise ValueError("expected PD samples in ns")
    bad=mismatch(STACK,samples["target"])
    if bad:raise ValueError("unsupported measurement identity: "+", ".join(bad))
    if any(not isinstance(v,str) or not re.fullmatch("[0-9a-f]{64}",v) for v in samples["sources"].values()):
        raise ValueError("expected lowercase archive SHA-256")
    groups={r:defaultdict(list) for r in FIELDS}
    ids=set()
    for row in samples["samples"]:
        r=row["role"];n=row["tokens"];values=row["ns"]
        if r not in FIELDS or not valid_width(r,n) or values.keys()!=set(FIELDS[r]):
            raise ValueError("unexpected stage, width or fields")
        if any(type(v) is not int or v<0 for v in values.values()) or sum(values.values())<=0:
            raise ValueError("expected nonnegative stage times and positive service")
        source=samples["sources"].get(row["archive"]);key=source,row["id"],r
        if not source or key in ids:
            raise ValueError("unbound or duplicate measurement")
        ids.add(key)
        groups[r][n].append(values)
    def summarize(role,rows):
        return dict(count=len(rows),ns={k:round(median(v[k] for v in rows)) for k in FIELDS[role]})
    anchors={};pooled={}
    for role,g in groups.items():
        if not g:raise ValueError("no samples for "+role)
        anchors[role]=[dict(tokens=n,**summarize(role,g[n])) for n in sorted(g)]
        pooled[role]=summarize(role,[x for v in g.values() for x in v])
    profile=dict(schema=SCHEMA,unit="ns",target=samples["target"],sources=samples["sources"],
                 input_digest=digest(samples),anchors=anchors,pooled=pooled)
    return profile|dict(content=digest(profile))

def inspect_profile(profile,target):
    if profile["schema"]!=SCHEMA or profile["unit"]!="ns":
        raise ValueError("unsupported PD price schema or units")
    if digest({k:v for k,v in profile.items() if k!="content"})!=profile["content"]:
        raise ValueError("changed PD price record")
    diff=sorted(set(mismatch(STACK,profile["target"])+mismatch(STACK,target)))
    return dict(status="refused" if diff else "matched",differences=diff,
        support={r:[[a["tokens"],a["count"]] for a in anchors] for r,anchors in profile["anchors"].items()},
        source=profile["input_digest"],unit="ns",evidence="prepared_components")

def quote(profile,target,query):
    status=inspect_profile(profile,target)
    if status["differences"]:return status
    r=query["role"];n=query["tokens"];mode=query.get("method","staged")
    link=query.get("wire","profile")
    if mode not in ("staged","pooled") or link not in ("profile","external"):
        raise ValueError("unknown pricing method or wire owner")
    if r not in FIELDS:return dict(status="refused",reason="unsupported_role")
    anchors=profile["anchors"][r]
    widths=[a["tokens"] for a in anchors]
    if not valid_width(r,n) or not widths[0]<=n<=widths[-1]:
        return dict(status="refused",reason="outside_width_or_alignment",role=r,support=widths)
    hi=bisect_left(widths,n)
    a,b=anchors[hi if widths[hi]==n else hi-1],anchors[hi]
    if mode=="pooled":
        cost=profile["pooled"][r]["ns"].copy()
        origin="pooled";bounds=[widths[0],widths[-1]]
    else:
        bounds=[a["tokens"],b["tokens"]]
        if a is b:
            cost=a["ns"].copy();origin="sample_median"
        else:
            left=b["tokens"]-n;right=n-a["tokens"];d=left+right
            cost={k:(a["ns"][k]*left+b["ns"][k]*right+d//2)//d for k in FIELDS[r]}
            origin="interpolation"
    z=dict(status="priced",evidence="prepared_components",role=r,tokens=n,source=profile["input_digest"],
           origin=origin,bounds=bounds,ns=cost)
    if r=="remote":
        z.update(wire=link,bytes=n//STACK["page"]*STACK["page_bytes"]+STACK["header"])
        if link=="external":z["isolated_wire_reference_ns"]=cost.pop("transfer")
    z["service_ns"]=sum(cost.values())
    return z

def check_live(profile,target,config):
    if config["schema"]!="ServeFold.live24/1":raise ValueError("expected live24/1")
    state=inspect_profile(profile,target)
    c=dict(p=len(config["p"]),d=len(config["d"]),page_bytes=config["wire"]["page_bytes"],
           scope="online",first=config.get("first_token","P"))
    if c["first"] not in ("P","D"):raise ValueError("unknown live first_token")
    differences=set(state["differences"])
    differences.update(mismatch(STACK,target|c))
    for row in config["p"]+config["d"]:
        if row[0]!=STACK["usable_pages"]:differences.add("usable_pages")
        if row[1]!=STACK["batch"]:differences.add("batch")
    if any(r[4]!=STACK["budget"] for r in config["p"]):differences.add("budget")
    if config.get("deployment","split")!="split":differences.add("deployment")
    if config.get("prefill_cache",False):differences.add("prefill_cache")
    if config.get("prefill_coalesce",False):differences.add("prefill_coalesce")
    if config.get("d_reservation","pages")!="pages":differences.add("d_reservation")
    if any(x["d"]!=STACK["outputs"] for x in config["requests"]):differences.add("outputs")
    support=[(a[0][0],a[-1][0]) for r,a in state["support"].items() if r in ("P","remote")]
    for x in config["requests"]:
        n=x["p"]-STACK["suffix"]
        if not valid_width("remote",n):differences.add("suffix_or_alignment")
        elif any(not a<=n<=b for a,b in support):differences.add("width")
        if x["p"]+x["d"]>STACK["context"]:differences.add("context")
    # ExampleConnector ships only full pages plus a file header. Live24 reserves
    # whole pages for the prompt including the two suffix positions.
    differences.add("packet_layout")
    return dict(status="refused",differences=sorted(differences),reason="no_matching_online_PD_measurement",
                first_token=c["first"],usable_as="component_diagnostics_only",source=profile["input_digest"])

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    load=lambda x:json.loads(Path(x).read_bytes())
    p.add_argument("file",type=load)
    p.add_argument("--target",type=load)
    op=p.add_mutually_exclusive_group()
    op.add_argument("--fit",type=Path);op.add_argument("--query",type=load);op.add_argument("--live",type=load)
    a=p.parse_args(argv)
    if a.fit:
        z=fit(a.file)
        with a.fit.open("x",encoding="utf8") as f:json.dump(z,f,indent=2)
        result=inspect_profile(z,z["target"])
    else:
        if a.target is None:p.error("--target is required to inspect or quote")
        if a.live is not None:result=check_live(a.file,a.target,a.live)
        elif a.query is not None:result=quote(a.file,a.target,a.query)
        else:result=inspect_profile(a.file,a.target)
    print(json.dumps(result))
    return 0
if __name__=="__main__":raise SystemExit(cli(__import__("sys").argv[1:]))
