"""Sarathi FCFS, static chunks, one stage, 16-token pages. Optional pinned CPU oracle."""
import argparse
import json
import sys
from collections import deque
from pathlib import Path

FIELDS=("step","free_dispatch","free_end","victims","admissions","grants",
        "state","completed","waiting_count","waiting_head")
REV="ceaa0660ea2487976101a8167aad5c8046e85b27"

def bind(root,cfg,rows,capped):
    if not __debug__:raise RuntimeError("upstream validation requires assertions")
    sys.path.insert(0,str(Path(root).resolve()/"simulator_v9/sarathi"))
    from native import Native,upstream,OBS
    if upstream.COMMIT!=REV or OBS!=FIELDS:raise ValueError("unpinned controller")
    n=Native(dict(cfg,dynamic=False),[(p,d) for _,p,d,_ in rows],False)
    for i,(t,p,d,_) in enumerate(rows):
        seq=upstream.Sequence(i,"",[i+1]*p,16,-1,t,upstream.NS(stop=(),max_tokens=d,ignore_eos=True))
        n.sched.add_seq(seq)
        n.mgr.add_seq(seq)
    n.next_id=len(rows)
    if capped:
        reset=n.mgr._preempt_seq
        def keep_remaining(i):
            s=n.mgr.seq_map[i]
            s.sampling_params.max_tokens=rows[i][2]-s.state.num_output_tokens
            reset(i)
        n.mgr._preempt_seq=keep_remaining
    def observe(j,now):
        upstream.clock.tick=now
        ob,_=n.step(j)
        return ob
    return observe

def replay(task,model=None,native_root=None,capped=False):
    rows=task["rows"]
    cfg={k:task[k] for k in ("batch","budget","pages","max_model_len")}
    batch,q,cap=cfg["batch"],cfg["budget"],cfg["pages"]
    arrival,prompt,limit,keys=map(list,zip(*rows,strict=True))
    if arrival!=sorted(arrival) or min(arrival)<0 or min(prompt+limit+[cap,batch])<1 or q<batch:
        raise ValueError("invalid arrivals, lengths or resource bounds")
    if set(keys)!={-1}:raise ValueError("no prefix sharing")
    floor=cap//100
    if max(p+d for p,d in zip(prompt,limit))>min(cfg["max_model_len"],16*(cap-max(1,floor))):
        raise ValueError("context too long to guarantee independent progress")
    if model and (model["schema"]!="ServeFold.free22/1" or model["unit"]!="ns" or q>384 or batch>12):
        raise ValueError("unsupported proxy clock")
    oracle=bind(native_root,cfg,rows,capped) if native_root else None
    waiting=deque(range(len(rows)));active=[];free=cap;now=0
    pos=[0]*len(rows);local=pos.copy();held=pos.copy();total=pos.copy()
    times=[[t,None,None,None] for t in arrival];events=[]
    while waiting or active:
        if not active:now=max(now,arrival[waiting[0]])
        j=len(events)+1
        if j>task.get("max_steps",100000):raise RuntimeError("progress limit")
        victims=[];admit=[];grants=[];done=[];partial=[];current=[]
        old=deque(sorted(active,key=arrival.__getitem__))
        def pages(i):return (prompt[i]+local[i]+15)//16
        while old:
            i=old.popleft()
            if pos[i]<prompt[i]:
                partial.append(i)
                continue
            if free==0:
                v=old.pop() if old else i
                victims.append(v);waiting.appendleft(v)
                free+=held[v];held[v]=0
                if i==v:continue
            free-=pages(i)-held[i];held[i]=pages(i)
            grants.append((i,0));current.append(i)
        budget=q-len(grants)
        for i in partial:
            k=min(budget,prompt[i]-pos[i])
            if k:grants.append((i,k));budget-=k
            current.append(i)
        while waiting and len(current)<batch and budget>0:
            i=waiting[0]
            if arrival[i]>now or free-pages(i)<floor:break
            k=min(budget,prompt[i]-pos[i])
            if not k:break
            admit.append(waiting.popleft());current.append(i)
            held[i]=pages(i);free-=held[i]
            grants.append((i,k));budget-=k
        dispatch=free
        if not grants:raise RuntimeError("empty native grant is outside the supported scope")
        # Re-entry sees the old cursor. The sequence manager resets after dispatch.
        for i in victims:
            prompt[i]+=local[i];pos[i]=local[i]=0
        w=q-budget;dec=sum(k==0 for _,k in grants)
        end=now+(model["fixed_ns"][w]+model["decode_ns"][dec] if model else 1)
        for i,k in grants:
            if times[i][1] is None:times[i][1]=now
            if k:pos[i]+=k
            else:
                local[i]+=1;total[i]+=1
                if total[i]==1:times[i][2]=end
                if (total[i] if capped else local[i])==limit[i]:
                    done.append(i);times[i][3]=end
        state=[(i,prompt[i],pos[i],local[i],total[i],held[i]) for i in current]
        for i in done:free+=held[i];held[i]=0
        active=[i for i in current if i not in done]
        ob=(j,dispatch,free,victims,admit,grants,state,done,len(waiting),waiting[0] if waiting else -1)
        if oracle:
            raw=oracle(j,now)
            for field,left,right in zip(FIELDS,ob,raw,strict=True):
                if left!=right:raise ValueError((j,field,left,right))
        events.append(dict(zip(FIELDS,ob),start=now,end=end))
        now=end
    if free!=cap or (capped and total!=limit):raise RuntimeError("delivery or page leak")
    return dict(schema="ServeFold.sarathi22/1",oracle=REV if oracle else None,
        policy="remaining" if capped else "native_restart",clock="proxy_ns" if model else "unit_step",
        events=events,times=times,delivered=total,extra=sum(total)-sum(limit),
        victims=sum(len(o["victims"]) for o in events),
        reentries=sum(len(set(o["admissions"])&set(o["victims"])) for o in events))

def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("task",type=Path);p.add_argument("--model",type=Path)
    p.add_argument("--native-root",type=Path);p.add_argument("--remaining",action="store_true")
    p.add_argument("--out",type=Path)
    a=p.parse_args(argv)
    r=replay(json.loads(a.task.read_text()),json.loads(a.model.read_text()) if a.model else None,a.native_root,a.remaining)
    if a.out:
        with a.out.open("x") as f:json.dump(r,f)
        r["steps"]=len(r.pop("events"))
    print(json.dumps(r))
    return 0
if __name__=="__main__":raise SystemExit(cli(sys.argv[1:]))
