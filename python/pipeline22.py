"""Two-stage vLLM synchronous PP. Times are host monotonic ns unless marked CUDA."""
from collections import defaultdict
from statistics import median

SCHEMA="ServeFold.pipeline22/1"

def trace(r):
    """Align actual stage markers by ordered microbatch, conserving host wall time."""
    q0,q1=(rank["events"] for rank in r["ranks"])
    if len(q0)!=len(q1) or len(q0)!=3*len(r["frames"]):raise ValueError("marker count")
    last=r["base"]
    for j,f in enumerate(r["frames"]):
        a,b,c=q0[3*j:3*j+3];u,v,w=q1[3*j:3*j+3]
        if [x[0] for x in (a,b,c,u,v,w)]!=["forward","isend_tensor_dict","sample","irecv_tensor_dict","forward","sample"]:
            raise ValueError("stage order")
        t=sum(x[1] for x in f["batch"])
        sizes={k:y[2] for k,y in b[4].items()}
        if sizes!={k:y[2] for k,y in u[4].items()} or sizes!=dict(hidden_states=t*8192,residual=t*8192):
            raise ValueError("activation payload")
        if not (f["schedule"]<=f["dispatch"]<=a[1]<=a[2]<=b[1]<=b[2]<=c[1]<=c[2]
                and f["dispatch"]<=u[1]<=u[2]<=v[1]<=v[2]<=w[1]<=w[2]<=f["update"]<=f["committed"]<=f["end"]
                and f["return_call"]==f["call"]+1):raise ValueError("stage clocks")
        yield dict(step=j,tokens=t,activation=sum(sizes.values()),dispatch=f["dispatch"],launch=f["call"],
             f0=a[1:3],send=b[1:3],sample0=c[1:3],recv=u[1:3],f1=v[1:3],sample1=w[1:3],
             cuda0=a[3],cuda1=v[3],update=f["update"],commit=f["committed"],end=f["end"],
             overlap=max(0,last-f["start"]),exclusive=f["end"]-max(last,f["start"]),idle=max(0,f["start"]-last))
        last=f["end"]

def bucket(t):
    return t if t<=12 else 64*((t+63)//64)

def fit(runs):
    bins=defaultdict(list)
    enqueue=[];issue=[];total=0;tokens=0
    for r in runs:
        enqueue.extend(v["enqueue"]-v["enqueue_start"] for v in r["records"].values())
        for z,f in zip(trace(r),r["frames"]):
            a,b=z["f0"];c,d=z["f1"];w=z["sample1"][1]
            issue.append(r["calls"][f["call"]][1]-f["start"])
            bins[bucket(z["tokens"])].append(dict(front=a-f["start"],host0=b-a,cuda0=z["cuda0"],
                handoff=c-b,host1=d-c,cuda1=z["cuda1"],receive=c-z["recv"][0],
                sample=max(0,w-max(d,c+z["cuda1"],a+z["cuda0"]+z["cuda1"])),
                feedback=f["end"]-w,alone=r["max_inflight"]==1))
            total+=z["exclusive"];tokens+=z["tokens"]
    def mid(seq):return round(median(seq))
    allobs=sum(bins.values(),[])
    active=[x for x in allobs if not x["alone"]]
    def stats(a):
        return {k:mid(x[k] for x in a) for k in a[0] if k!="alone"}
    short=[x for t,y in bins.items() for x in y if t<=12 and not x["alone"]]
    return dict(schema=SCHEMA,unit="ns",enqueue=mid(enqueue),issue=min(issue),
          per_token=round(total/tokens),steps=len(allobs),handoff=mid(x["handoff"] for x in allobs if x["alone"]),
          receive=mid(x["receive"] for x in active),
          profile={str(t):stats(([x for x in y if not x["alone"]] or short) if t<=12 else y) for t,y in bins.items()})

def predict(model,rows,pages,entry=None):
    """entry optionally forces measured call of admission, only for control audits."""
    if model["schema"]!=SCHEMA or not 144<=pages<=288:raise ValueError("unsupported profile or budget")
    if any(g!=-1 or p+d>2048 or min(p,d)<1 or t<0 for t,p,d,g in rows) or rows!=sorted(rows,key=lambda r:r[0]):
        raise ValueError("need ordered private requests within context")
    n=len(rows);cur=[0]*n;out=[0]*n;alloc=[0]*n
    live=[];wait=[];pending=None;free=pages;next_id=call=tick=h0=g0=last=0
    records=[[r[0],None,None,None,0,0,0] for r in rows];frames=[]
    while next_id<n or live or wait or pending:
        if not (live or wait or pending):tick=max(tick,rows[next_id][0])
        while next_id<n and (entry[next_id]<=call if entry is not None else rows[next_id][0]<=tick):
            wait.append(next_id);next_id+=1;tick+=model["enqueue"]
        batch=[];lost=[];left=384
        for i in live.copy():
            if not left or i not in live:break
            k=min(left,rows[i][1]+out[i]-cur[i])
            if not k:continue
            need=(cur[i]+k+15)//16-alloc[i]
            while need>free and i in live:
                v=live.pop();lost.append(v);wait.insert(0,v)
                free+=alloc[v];alloc[v]=cur[v]=0;records[v][5]+=1
            if i not in live:break
            batch.append([i,k,cur[i],out[i]])
            alloc[i]+=need;free-=need;left-=k
        while wait and not lost and left and len(live)<12:
            i=wait[0];want=rows[i][1]+out[i]
            if (want+15)//16>free:break
            wait.pop(0);live.append(i)
            k=min(want,left);alloc[i]=(k+15)//16
            free-=alloc[i];left-=k
            batch.append([i,k,0,out[i]])
        old=pending;pending=None
        if batch:
            t=384-left
            for i,k,_,_ in batch:
                if records[i][1] is None:records[i][1]=tick
                cur[i]+=k;records[i][6]+=k
            key=min(map(int,model["profile"]),key=lambda a:(abs(a-bucket(t)),a))
            x=model["profile"][str(key)]
            a=max(h0,tick+x["front"]);h0=a+x["host0"]
            g0=max(a,g0)+x["cuda0"]
            c=max(last+model["receive"],h0+model["handoff"])
            w=max(c+x["host1"],max(c,g0)+x["cuda1"])+x["sample"]
            last=w+x["feedback"]
            pending=dict(call=call,batch=batch,preempt=sorted(lost),launch_free=free,
                         start=tick,end=last,f0=a,gpu0_done=g0,f1=c,sample_done=w,activation=t*16384)
            frames.append(pending);tick+=model["issue"]
        if old:
            tick=max(tick,old["end"])
            for i,k,p,before in old["batch"]:
                if p+k<rows[i][1]+before:continue
                if before==0:records[i][2]=tick
                out[i]+=1
                if out[i]==rows[i][2]:
                    records[i][3]=tick
                    if i in live:live.remove(i)
                    else:wait.remove(i)
                    free+=alloc[i];alloc[i]=0
        elif not batch:raise ValueError("no progress")
        call+=1
    if free!=pages:raise ValueError("leaked pages")
    return dict(records=records,frames=frames)

def decide(tp,pp,ttft=900000000,e2e=1400000000):
    def cost(rows):
        failed=sum(f-t>ttft or e-t>e2e for t,_,f,e,*_ in rows)
        return [failed,max(x[3] for x in rows)]
    if [r[0] for r in tp]!=[r[0] for r in pp]:raise ValueError("different clients")
    scores={"TP2":cost(tp),"PP2":cost(pp)}
    best=min(scores,key=scores.get)
    return dict(cost=scores,rank=best,deploy=best if scores[best][0]*10<=len(pp) else None)
