"""Synchronous two-rank service. Control adapted from F/pipeline22, independent clocks."""
from collections import defaultdict, deque, OrderedDict
from statistics import median

def bucket(n):
    return n if n<=12 else (n+63)//64*64

def fit(runs,observations):
    bins=defaultdict(list)
    cost=tokens=0
    for _,v in observations:
        bins[int(v["paired"]),bucket(v["tokens"])].append(v)
        cost+=v["exclusive"]
        tokens+=v["tokens"]
    def mid(seq):return round(median(seq))
    fields="dispatch front0 cpu0 cuda0 send send_cpu mark0 front1 handoff cpu1 cuda1 sample post".split()
    prices=[dict(paired=p,bucket=t,n=len(vals),**{k:max(0,mid(z[k] for z in vals)) for k in fields})
            for (p,t),vals in sorted(bins.items())]
    return dict(schema="ServeFold.stages22/1",prices=prices,ns_per_token=round(cost/tokens),
        enqueue=mid(x["enqueue"]-x["enqueue_start"] for r in runs for x in r["records"].values()),
        issue=mid(e-s for r in runs for i,(s,e,b) in enumerate(r["calls"]) if b and (not i or not r["calls"][i-1][2])))

class Stages:
    def __init__(self,model,mode):
        self.price={p:[x for x in model["prices"] if x["paired"]==p] for p in (0,1)}
        self.mode=mode
        self.unit=model["ns_per_token"]
        self.host0=self.host1=self.dev0=self.dev1=self.finish=0
    def launch(self,start,n,paired):
        s=max(self.finish,start) if self.mode=="serial" else start
        if self.mode=="flat":
            self.finish=max(start,self.finish)+self.unit*n
            return dict(dispatch=start,end=self.finish)
        b=bucket(n)
        x=min(self.price[int(paired and self.mode!="serial")],key=lambda x:(abs(x["bucket"]-b),x["bucket"]))
        dispatch=s+x["dispatch"]
        a=max(dispatch,self.host0)+x["front0"]
        tx=a+x["cpu0"]+x["send"]
        self.dev0=max(a,self.dev0)+x["cuda0"]
        self.host0=tx+x["send_cpu"]+x["mark0"]
        rx=max(self.host1,dispatch)+x["front1"]
        f1=max(tx,rx)+x["handoff"]
        self.dev1=max(self.dev1,f1)+x["cuda1"]
        w=max(self.dev0,self.dev1,f1+x["cpu1"])+x["sample"]
        q0=max(0,a-dispatch-x["front0"])
        q1=max(0,rx-dispatch-x["front1"])
        self.host1=w
        self.finish=w+x["post"]
        return dict(dispatch=dispatch,f0=a,send=tx,recv=rx,f1=f1,sample_done=w,end=self.finish,
                    cuda0=x["cuda0"],cuda1=x["cuda1"],q0=q0,q1=q1,post=x["post"])

def predict(model,rows,pages,mode="pipeline",entry=None):
    if model["schema"]!="ServeFold.stages22/1" or mode not in ("pipeline","flat","serial"):
        raise ValueError("profile or mode")
    if not 144<=pages<=288 or not rows or rows!=sorted(rows,key=lambda r:r[0]) or any(
        g!=-1 or p+d>2048 or min(p,d)<1 or t<0 for t,p,d,g in rows):
        raise ValueError("P16 B12 Q384, 144..288 pages, ordered private context <=2048")
    n=len(rows)
    cur=[0]*n
    out=[0]*n
    alloc=[0]*n
    records=[[t,None,None,None,0,0,0] for t,*_ in rows]
    live=[]
    wait=deque()
    pending=None
    free=pages
    idx=call=tick=peak=0
    # Preserve the FIFO of idle physical slots. Only a preempted sequence
    # can match its own full pages. Its final position must run again.
    slots=OrderedDict.fromkeys(range(pages))
    vacant=pages
    def release(i,retain):
        nonlocal vacant,free
        for j in reversed(range(alloc[i])):
            if retain and 16*(j+1)<=cur[i]:slots[i,j]=None
            else:
                slots[vacant]=None
                vacant+=1
        free+=alloc[i]
        alloc[i]=cur[i]=0
    frames=[]
    arrivals=[]
    engine=Stages(model,mode)
    while idx<n or live or wait or pending:
        if not (live or wait or pending):tick=max(tick,rows[idx][0])
        while idx<n and (entry[idx]<=call if entry is not None else rows[idx][0]<=tick):
            wait.append(idx)
            arrivals.append(call)
            idx+=1
            tick+=model["enqueue"]
        old,pending=pending,None
        left=384
        batch=[]
        lost=[]
        for i in live.copy():
            if not left or i not in live:break
            k=min(left,rows[i][1]+out[i]-cur[i])
            if not k:continue
            need=(cur[i]+k+15)//16-alloc[i]
            while free<need and i in live:
                v=live.pop()
                wait.appendleft(v)
                release(v,True)
                lost.append(v)
                records[v][5]+=1
            if i not in live:break
            batch.append([i,k,cur[i],out[i]])
            for _ in range(need):slots.popitem(last=False)
            alloc[i]+=need
            free-=need
            left-=k
        while wait and left and not lost and len(live)<12:
            i=wait[0]
            want=rows[i][1]+out[i]
            if (want+15)//16>free:break
            live.append(wait.popleft())
            hit=0
            while hit+16<want and (i,hit//16) in slots:
                del slots[i,hit//16]
                hit+=16
            cur[i]=hit
            records[i][4]+=hit
            k=min(left,want-hit)
            batch.append([i,k,hit,out[i]])
            alloc[i]=(hit+k+15)//16
            for _ in range(alloc[i]-hit//16):slots.popitem(last=False)
            left-=k
            free-=alloc[i]
        if batch:
            peak=max(peak,1+int(old is not None))
            for i,k,_,_ in batch:
                if records[i][1] is None:records[i][1]=tick
                cur[i]+=k
                records[i][6]+=k
            pending=dict(call=call,batch=batch,preempt=sorted(lost),launch_free=free,start=tick,
                         activation=(384-left)*16384,**engine.launch(tick,384-left,old is not None))
            frames.append(pending)
            tick+=model["issue"]
        if old:
            tick=max(tick,old["end"])
            for i,k,p,before in old["batch"]:
                if p+k<rows[i][1]+before:continue
                if not before:records[i][2]=tick
                out[i]+=1
                if out[i]==rows[i][2]:
                    records[i][3]=tick
                    (live if i in live else wait).remove(i)
                    release(i,False)
            old.update(return_call=call,final_free=free,end=tick)
        elif not batch:raise ValueError("no progress")
        if free!=len(slots):raise ValueError("idle queue balance")
        call+=1
    if free!=pages:raise ValueError("page balance")
    return dict(frames=frames,records=records,max_inflight=peak,entry=arrivals,calls=call)

def choose(tp,pp):
    if [z[0] for z in tp]!=[z[0] for z in pp]:raise ValueError("different arrivals")
    def price(rows):
        return [sum(f-t>900000000 or e-t>1400000000 for t,_,f,e,*_ in rows),max(z[3] for z in rows)]
    cost=dict(TP2=price(tp),PP2=price(pp))
    rank=min(cost,key=cost.get)
    return dict(cost=cost,rank=rank,deploy=rank if cost[rank][0]*10<=len(pp) else None)

def execute(raw,plan,out,binary):
    import json
    from pathlib import Path
    from hashlib import sha256
    spec=json.loads(raw)
    result=dict(schema=spec["schema"],source=spec["source"],units="ns",input_sha256=sha256(raw).hexdigest(),
                sdk_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),arms={})
    for k,x in spec["cases"].items():
        y=predict(spec["model"],x["rows"],x["pages"])
        y["choice"]=choose(x["tp"],y["records"])
        result["arms"][k]=y
    out.mkdir()
    (out/"plan.json").write_bytes(raw)
    (out/"summary.json").write_text(json.dumps(result)+"\n",encoding="utf8")
    return result
