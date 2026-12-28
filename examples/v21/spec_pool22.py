"""Synchronous unchunked P16 model. One prefix namespace and full-page reuse."""
from dataclasses import dataclass,field
import argparse
import json
from pathlib import Path


def ngram(visible,limit):
    for n in range(min(3,len(visible)-1),0,-1):
        suffix=visible[-n:]
        for end in range(n,len(visible)):
            if visible[end-n:end]==suffix:
                return visible[end:end+limit]
    return []


@dataclass
class Request:
    ids:list
    n:int
    step:int
    sent:list=field(default_factory=list)
    cursor:int=0
    blocks:list=field(default_factory=list)

    @property
    def held(self):return len(self.blocks)

    def offer(self,width,cut,clip):
        visible=self.ids+self.sent
        if not self.held:
            return len(visible),[],[]
        k=min(width,self.n-len(self.sent)-1) if clip else width
        draft=ngram(visible,k)
        if cut and len(self.sent)>=2:
            return 1,[],draft
        return 1+len(draft),draft,[]


class Pages:
    """Free physical frames preserve their identities until overwritten."""
    def __init__(self,n):
        self.idle=dict.fromkeys(range(n))
        self.users=[0]*n
        self.keys=[None]*n
        self.index={}

    def prefix(self,visible):
        hits=[]
        # At least one position must be computed to get the next output.
        for end in range(16,len(visible),16):
            copies=self.index.get(tuple(visible[:end]))
            if not copies:break
            hits.append(next(iter(copies)))
        return hits

    def allocate(self,r,goal,hits):
        for block in hits:
            self.idle.pop(block,None)
            self.users[block]+=1
            r.blocks.append(block)
        while r.held<goal:
            block=next(iter(self.idle))
            del self.idle[block]
            key=self.keys[block]
            if key is not None:
                del self.index[key][block]
                if not self.index[key]:
                    del self.index[key]
            self.keys[block]=None
            self.users[block]=1
            r.blocks.append(block)
        # Running sequences make the known last token usable during this
        # scheduling pass. Unknown lookahead slots never publish a page.
        visible=r.ids+r.sent
        for k in range(len(visible)//16):
            b=r.blocks[k]
            if self.keys[b] is None:
                self.keys[b]=tuple(visible[:16*(k+1)])
                # Identical page-aligned prompts still compute their last page.
                # Evicting a duplicate must not hide another resident copy.
                self.index.setdefault(self.keys[b],{})[b]=None

    def release(self,r,keep=0):
        while r.held>keep:
            b=r.blocks.pop()
            self.users[b]-=1
            if not self.users[b]:
                self.idle[b]=None


def run(rows,capacity,spec_limit,intervention,read_target,*,retain=True,clip=False,
        observations=None,committed_only=False):
    """Targets are called only once issue and preemption decisions are final."""
    if min(capacity,spec_limit)<1 or not rows:
        raise ValueError("need a positive pool and draft budget")
    req=[Request(**x) for x in rows]
    if any(r.step<0 or r.n<1 or not r.ids for r in req):
        raise ValueError("invalid request")
    live=[]
    wait=[]
    pages=Pages(capacity)
    def probe(when):
        if observations is not None:
            for i,r in enumerate(req):
                prefix=tuple((r.ids+r.sent)[:16])
                note[f"{when}_{i}"]=(prefix in pages.index if len(prefix)==16 and
                                    (i in live or i in wait) else None)
    events=[]
    step=0
    done=0
    while done<len(req):
        wait.extend(i for i,r in enumerate(req) if r.step==step)
        note=dict(step=step)
        probe("before_schedule")
        event=dict(step=step,submitted=sum(r.step<=step for r in req),free=len(pages.idle),
                   victims=[],suppress={},grants=[])
        for i in live.copy()+wait.copy():
            r=req[i]
            if i in event["victims"]:
                continue
            paid,draft,removed=r.offer(spec_limit,intervention and i==0,clip)
            if removed:
                event["suppress"][str(i)]=removed
            goal=max(r.held,(r.cursor+paid+15)//16)
            if goal>capacity:
                raise ValueError(f"request {i} does not fit alone")
            hits=[]
            if i in live:
                while goal-r.held>len(pages.idle):
                    victim=live.pop()
                    pages.release(req[victim])
                    req[victim].cursor=0
                    wait.insert(0,victim)
                    event["victims"].append(victim)
                    if victim==i:
                        break
                if i in event["victims"]:
                    break
            else:
                hits=pages.prefix(r.ids+r.sent)
                need=goal-sum(bool(pages.users[b]) for b in hits)
                if event["victims"] or need>len(pages.idle):
                    break
                r.cursor=len(hits)*16
                paid-=r.cursor
                live.append(i)
                wait.remove(i)
            pages.allocate(r,goal,hits)
            event["grants"].append(dict(id=i,paid=paid,position=r.cursor,draft=draft,issued=goal))
        event["dispatch"]=len(pages.idle)
        if observations is not None:
            note.update(free=event["dispatch"],victims=sorted(event["victims"]),
                        shared=sum(n>1 for n in pages.users))
        probe("after_schedule")
        probe("before_update")
        for g in event["grants"]:
            i=g["id"]
            r=req[i]
            raw=[]
            unseen=False
            for j in range(len(g["draft"])+1):
                if committed_only and len(r.sent)+j==r.n:
                    unseen=True
                    break
                token=read_target(i,len(r.sent)+j)
                raw.append(token)
                if j==len(g["draft"]) or token!=g["draft"][j]:
                    break
            emitted=raw[:r.n-len(r.sent)]
            r.sent.extend(emitted)
            r.cursor+=g["paid"]-len(g["draft"])+len(raw)-1
            if len(r.sent)==r.n:
                live.remove(i)
                done+=1
                pages.release(r)
            elif not retain:
                pages.release(r,(r.cursor+15)//16)
            g.update(raw=None if unseen else raw,emitted=emitted,
                     cursor=None if unseen else r.cursor,retained=r.held)
        event["end"]=len(pages.idle)
        probe("after_update")
        if observations is not None:observations.append(note)
        events.append(event)
        step+=1
    return events


def frontier(events):
    b=[(e["step"],g["paid"]) for e in events for g in e["grants"] if g["id"]==1]
    return dict(b_admit=b[0][0],b_last=b[-1][0],b_paid=sum(v for _,v in b),
                b_preempt=sum(1 in e["victims"] for e in events))


def compare(path):
    data=json.loads(path.read_bytes())
    if data["schema"]!="ServeFold.pressure22/1":
        raise ValueError("unknown pressure contract")
    report=[]
    for label,c in data["cases"].items():
        def replay(**change):
            return run(c["rows"],c["capacity"],c["spec_limit"],c["intervention"],
                       lambda i,j:c["outputs"][i][j],**change)
        events=replay()
        if events!=c["events"]:
            for k,(x,y) in enumerate(zip(events,c["events"])):
                if x!=y:
                    raise ValueError((label,k,x,y))
            raise ValueError((label,"event count",len(events),len(c["events"])))
        trim=replay(retain=False)
        clip=replay(clip=True)
        report.append(dict(case=label,events=len(events),grants=sum(len(e["grants"]) for e in events),
                           real=frontier(events),trim=frontier(trim),clip=frontier(clip),
                           trim_first=next((k for k,(x,y) in enumerate(zip(events,trim)) if x!=y),None),
                           clip_first=next((k for k,(x,y) in enumerate(zip(events,clip)) if x!=y),None)))
    return dict(evidence=data["evidence"],cases=report)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("pressure",type=Path)
    print(json.dumps(compare(p.parse_args().pressure),indent=2))
