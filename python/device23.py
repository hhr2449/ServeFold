"""Measured KV stage prices. Python 3.10+, integer nanoseconds."""
import argparse
import json
from pathlib import Path

TARGET="vllm-0.31.0/Qwen3-8B-BF16/2x4090/ExampleConnector/AF_UNIX/d4"
STAGES=("transfer","verify","publish","register","first","decode","release")
PAGE=16
PAGE_BYTES=2359296
HEADER=3168

def quote(model,kv,target):
    if model["schema"]!="ServeFold.device23/1" or model["unit"]!="ns":raise ValueError("unsupported profile")
    if target!=model["target"] or target!=TARGET:return dict(status="refused",reason="different_stack")
    anchors=model["anchors"]
    if type(kv)!=int or kv%PAGE or not anchors[0]["kv"]<=kv<=anchors[-1]["kv"]:
        return dict(status="refused",reason="unaligned_or_outside_calibration")
    lo,hi=next((a,b) for a,b in zip(anchors,anchors[1:]) if a["kv"]<=kv<=b["kv"])
    den=hi["kv"]-lo["kv"]
    cost={}
    for k in STAGES:
        value=lo[k]*(hi["kv"]-kv)+hi[k]*(kv-lo["kv"])
        cost[k+"_ns"]=(value+den//2)//den
    return dict(status="priced",kv=kv,pages=kv//PAGE,bytes=kv//PAGE*PAGE_BYTES+HEADER,
        origin="observed_median" if kv in (lo["kv"],hi["kv"]) else "interpolated",
        bounds=[lo["kv"],hi["kv"]],**cost)

def timeline(q,sent_ns,free_ns,received_ns=None):
    """Caller owns link sharing and decoder availability. Never add wire time twice."""
    if q["status"]!="priced":raise ValueError("unpriced request")
    rx=sent_ns+q["transfer_ns"] if received_ns is None else received_ns
    if min(sent_ns,free_ns)<0 or rx<sent_ns:raise ValueError("event order")
    start=max(rx,free_ns)
    result=dict(sent=sent_ns,received=rx,start=start,wait=start-rx)
    t=start
    for name,label in zip(STAGES[1:],("verified","published","registered","first","finish","released")):
        t+=q[name+"_ns"]
        result[label]=t
    return result

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("model",type=Path);p.add_argument("kv",type=int)
    p.add_argument("--target",default=TARGET)
    p.add_argument("--send-ns",type=int,default=0);p.add_argument("--free-ns",type=int,default=0)
    p.add_argument("--receive-ns",type=int)
    a=p.parse_args(argv)
    q=quote(json.loads(a.model.read_bytes()),a.kv,a.target)
    if q["status"]=="priced":q["events"]=timeline(q,a.send_ns,a.free_ns,a.receive_ns)
    print(json.dumps(q))
    return 0

if __name__=="__main__":raise SystemExit(cli(__import__("sys").argv[1:]))
