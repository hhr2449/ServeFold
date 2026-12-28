"""Predict a single decoder behind two independent AF_UNIX receive streams (ns)."""
def predict(model,kv,lag,policy):
    if model["schema"]!="ServeFold.kvready22/1" or policy not in ("ready","barrier"):raise ValueError("configuration")
    if len(kv)!=2 or len(lag)!=2 or min(lag)<0 or not 256<=kv[0]<kv[1]<=752 or any(n%16 for n in kv):
        raise ValueError("expected a short and a long aligned KV payload")
    def price(k,n):
        lo,hi=model["points"]
        return lo[k]+round((hi[k]-lo[k])*(n-lo["kv"])/(hi["kv"]-lo["kv"]))
    recv=[a+price("transfer",n) for a,n in zip(lag,kv)]
    order=sorted(range(2),key=lambda i:(recv[i],i)) if policy=="ready" else [1,0]
    t=max(recv) if policy=="barrier" else 0
    events={}
    for i in order:
        start=max(recv[i],t)
        t=start+price("service",kv[i])
        events[str(i)]=dict(receive=recv[i],wait=start-recv[i],start=start,
            registered=start+price("service_ready",kv[i]),finish=t)
    short,long=[events[str(i)]["finish"] for i in range(2)]
    return dict(order=order,events=events,sum=short+long,priority=short+2*long,drain=max(short,long))

def select(model,kv,lag):
    arms={p:predict(model,kv,lag,p) for p in ("barrier","ready")}
    return dict(arms=arms,picks={k:min(arms,key=lambda p:arms[p][k]) for k in ("sum","priority","drain")})
