"""PP admission with persistent reusable full pages. Uses the original stage price profile."""
from pipeline22 import SCHEMA,bucket,decide,trace,fit

def predict(model,rows,pages,entry=None):
    """entry optionally forces measured call of admission, only for control audits."""
    if model["schema"]!=SCHEMA or not 144<=pages<=288:raise ValueError("unsupported profile or budget")
    if any(g!=-1 or p+d>2048 or min(p,d)<1 or t<0 for t,p,d,g in rows) or rows!=sorted(rows,key=lambda r:r[0]):
        raise ValueError("need ordered private requests within context")
    n=len(rows);cur=[0]*n;out=[0]*n;alloc=[0]*n
    pool=[None]*pages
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
                pool.extend((v,j) if 16*(j+1)<=cur[v] else None for j in reversed(range(alloc[v])))
                free+=alloc[v];alloc[v]=cur[v]=0;records[v][5]+=1
            if i not in live:break
            batch.append([i,k,cur[i],out[i]])
            del pool[:need]
            alloc[i]+=need;free-=need;left-=k
        while wait and not lost and left and len(live)<12:
            i=wait[0];want=rows[i][1]+out[i]
            if (want+15)//16>free:break
            wait.pop(0);live.append(i)
            hit=0
            while hit+16<want and (i,hit//16) in pool:
                pool.remove((i,hit//16))
                hit+=16
            records[i][4]+=hit;cur[i]=hit
            k=min(want-hit,left);alloc[i]=(hit+k+15)//16
            del pool[:alloc[i]-hit//16]
            free-=alloc[i];left-=k
            batch.append([i,k,hit,out[i]])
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
                    pool.extend([None]*alloc[i])
                    free+=alloc[i];alloc[i]=0
        if len(pool)!=free:raise ValueError("page queue mismatch")
        if not old and not batch:raise ValueError("no progress")
        call+=1
    if free!=pages:raise ValueError("leaked pages")
    return dict(records=records,frames=frames)
