"""Decide between three dispatch rules for two preshipped packets and one local miss."""
import argparse,json,sys
from pathlib import Path
if __name__=="__main__":sys.path.insert(0,str(Path(__file__).resolve().parent))
from device24 import quote
from device23 import TARGET,timeline
from queue23 import RULES,metrics

def choose(profile,target,window,method="staged"):
    if window["target"]!=TARGET:return dict(status="refused",reason="window_stack")
    lengths=window["kv"]
    if len(lengths)!=2 or len(window["lag"])!=2 or not lengths[0]<lengths[1]:
        raise ValueError("expected two packets, short then long")
    if any(type(t) is not int or t<0 for t in window["lag"]+[window["local_at"],window["ttft_ns"],window["e2e_ns"]]):
        raise ValueError("offsets and deadlines must be nonnegative integer nanoseconds")
    costs=[]
    for i,n in enumerate(lengths+[window["local"]]):
        q=quote(profile,target,dict(role="remote" if i<2 else "local",tokens=n,method=method))
        if q["status"]!="priced":return q|dict(request=i)
        costs.append(q)
    return predict(window,costs)

def predict(w,costs):
    arrivals=w["lag"]+[w["local_at"]]
    ready=[t+q["ns"].get("transfer",0) for t,q in zip(arrivals,costs,strict=True)]
    arms={}
    for r in RULES:
        free=0;left=set(range(3));events=[None]*3;order=[]
        while left:
            free=max(free,min(ready[j] for j in left))
            if 1 in left and (r=="long" or (r=="urgent" and ready[1]<=free)):i=1
            else:i=min(left,key=lambda j:(ready[j],j))
            a=costs[i]["ns"]
            if i<2:
                q={"status":"priced",**{k+"_ns":v for k,v in a.items()}}
                event=timeline(q,arrivals[i],free,ready[i])
            else:
                begin=max(free,ready[i]);first=begin+a["first"];finish=first+a["decode"]
                event=dict(start=begin,wait=begin-ready[i],first=first,finish=finish,released=finish+a["release"])
            events[i]=event;order.append(i);left.remove(i)
            free=event["released"]
        arms[r]=metrics(w,events)|dict(order=order,events=events,release=free)
    rank=sorted(RULES,key=lambda r:(len(arms[r]["bad"]),arms[r]["priority"]))
    return dict(status="forecast",role="prepared",ready_ns=ready,prices=costs,arms=arms,rank=rank,
                deploy=rank[0] if not arms[rank[0]]["bad"] else None)

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    load=lambda x:json.loads(Path(x).read_bytes())
    for name in ("profile","target","window"):p.add_argument(name,type=load)
    p.add_argument("--method",choices=["staged","pooled"],default="staged")
    a=p.parse_args(argv)
    print(json.dumps(choose(a.profile,a.target,a.window,a.method)))
    return 0

if __name__=="__main__":raise SystemExit(cli(sys.argv[1:]))
