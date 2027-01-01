"""Single serial D choosing between received KV packets and one local miss."""
from device23 import quote,timeline,TARGET
RULES=("ready","urgent","long")

def local_price(model,n):
    a,b=model["local"]
    if not a["tokens"]<=n<=b["tokens"]:return None
    return {k:a[k]+round((n-a["tokens"])*(b[k]-a[k])/(b["tokens"]-a["tokens"]))
            for k in ("first","finish","released")}

def simulate(model,case,rule,mode="staged"):
    if rule not in RULES or mode not in ("staged","flat","barrier"):raise ValueError("unknown policy or clock")
    if case["target"]!=TARGET:return dict(status="refused",reason="target")
    wire=case["lag"]
    prices=[quote(model,x,TARGET) for x in case["kv"]]
    if len(prices)!=2 or len(wire)!=2 or case["kv"][0]>=case["kv"][1] or min(*wire,case["local_at"])<0:
        raise ValueError("short then long with nonnegative offsets required")
    local=local_price(model,case["local"])
    if local is None or any(p["status"]!="priced" for p in prices):return dict(status="refused",reason="out_of_domain")
    if mode=="flat":
        keys=[k for k in prices[0] if k.endswith("_ns")]
        avg={k:(prices[0][k]+prices[1][k]+1)//2 for k in keys}
        prices=[q|avg for q in prices]
    ready=[wire[i]+p["transfer_ns"] for i,p in enumerate(prices)]+[case["local_at"]]
    if mode=="barrier":ready[:2]=[max(ready[:2])]*2
    free=0;left=set(range(3));order=[];events=[None]*3
    while left:
        if rule=="long" and 1 in left:i=1
        elif rule=="urgent" and 1 in left and ready[1]<=free:i=1
        else:i=min(left,key=lambda h:(ready[h],h))
        if i<2:
            v=timeline(prices[i],wire[i],free,ready[i])
        else:
            t=max(free,ready[i])
            v=dict(start=t,wait=t-ready[i],**{k:t+x for k,x in local.items()})
        free=v["released"];order.append(i);events[i]=v;left.remove(i)
    return dict(status="predicted",order=order,events=events,wire_bytes=sum(p["bytes"] for p in prices))

def metrics(case,events):
    arrivals=case["lag"]+[case["local_at"]]
    ttft=[e["first"]-a for e,a in zip(events,arrivals)]
    last=[e["finish"]-a for e,a in zip(events,arrivals)]
    bad=[i for i in range(3) if ttft[i]>case["ttft_ns"] or last[i]>case["e2e_ns"]]
    return dict(ttft=ttft,e2e=last,bad=bad,priority=sum(last)+last[1],drain=max(e["finish"] for e in events))

def choose(arms):
    best=min(arms,key=lambda r:(len(arms[r]["bad"]),arms[r]["priority"],RULES.index(r)))
    return dict(rank=best,deploy=best if not arms[best]["bad"] else None)

def select(model,case,mode="staged"):
    forecasts={r:simulate(model,case,r,mode) for r in RULES}
    if forecasts["ready"]["status"]=="refused":return forecasts["ready"]
    stats={r:metrics(case,f["events"]) for r,f in forecasts.items()}
    return dict(status="forecast",**choose(stats),arms=stats,paths=forecasts)

def cli(argv):
    import json,argparse
    from pathlib import Path
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("model",type=Path);p.add_argument("case",type=Path)
    a=p.parse_args(argv)
    print(json.dumps(select(json.loads(a.model.read_bytes()),json.loads(a.case.read_bytes()))))
    return 0

if __name__=="__main__":raise SystemExit(cli(__import__("sys").argv[1:]))
