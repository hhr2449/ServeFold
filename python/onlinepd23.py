"""One live prefill worker, one decoder, two remote KV requests and one local miss."""
from device23 import TARGET, PAGE, PAGE_BYTES, HEADER, timeline

RULES = ("ready", "urgent", "long")
MODES = ("staged", "byte", "constant", "unbounded", "prepacked")
SOURCE = ("reset", "prefill", "p_tail", "pack")
GAPS = ("epoch","next","restart","submit","dispatch","local_start")
REMOTE = SOURCE + ("header", "transfer", "verify", "publish", "register", "first", "decode", "release")
LOCAL = ("first", "decode", "release")
SCALED = ("prefill", "pack", "transfer", "verify", "publish", "register")


def size(tokens):
    return tokens//PAGE * PAGE_BYTES + HEADER


def _price(anchors, field, value, names, mode):
    if not anchors[0][field] <= value <= anchors[-1][field]:
        raise ValueError("outside calibrated "+field+" range")
    a,b = next((a,b) for a,b in zip(anchors,anchors[1:]) if a[field] <= value <= b[field])
    n,k = b[field]-a[field],value-a[field]
    prices = {}
    for name in names:
        if mode=="byte" and name in SCALED:
            total = sum(size(x[field]) for x in anchors)
            v = (size(value)*sum(x[name] for x in anchors) + total//2)//total
        elif mode in ("constant","byte"):
            v = (sum(x[name] for x in anchors) + len(anchors)//2)//len(anchors)
        elif mode=="prepacked" and name in SOURCE:
            v = 0
        else:
            v = ((n-k)*a[name]+k*b[name]+n//2)//n
        if type(v) is not int or v<0:
            raise ValueError("expected nonnegative integer stage price")
        prices[name] = v
    return prices


def prices(clock,window,mode):
    if mode not in MODES or clock["schema"]!="ServeFold.onlineclock23/1" or clock["unit"]!="ns":
        raise ValueError("unsupported online price model")
    if clock["target"]!=TARGET:
        raise ValueError("different serving stack")
    kv=window["kv"]
    if (len(kv)!=2 or not all(type(n) is int and n>0 and n%PAGE==0 for n in kv)
            or kv[0]>=kv[1] or window["p_order"] not in ([0,1],[1,0])
            or window["slots"] not in (1,2)):
        raise ValueError("expected short/long aligned KV, order and one or two receive slots")
    if any(type(window[k]) is not int or window[k]<0 for k in ("local","local_at","ttft_ns","e2e_ns")):
        raise ValueError("invalid clock or local length")
    remote=[_price(clock["remote"],"kv",n,REMOTE,mode) for n in kv]
    local=_price(clock["local"],"tokens",window["local"],LOCAL,"staged")
    gaps={k:clock["gaps"][k] for k in GAPS}
    if any(type(v) is not int or v<0 for v in gaps.values()):
        raise ValueError("negative or fractional timing gap")
    if mode=="prepacked":
        gaps.update(epoch=0,next=0)
    return remote+[local],gaps


def score(w,ev):
    at=[0,0,w["local_at"]]
    first=[e["first"]-t for e,t in zip(ev,at)]
    finish=[e["finish"]-t for e,t in zip(ev,at)]
    ok=[f<=w["ttft_ns"] and t<=w["e2e_ns"] for f,t in zip(first,finish)]
    return dict(ttft_ns=first,e2e_ns=finish,ok=ok,score=[ok.count(False),sum(finish)+finish[1]])


def rank(arms):
    order=sorted(RULES,key=lambda r:arms[r]["score"])
    best=arms[order[0]]["score"]
    return dict(rank=order,pick=order[0],deploy=order[0] if best[0]==0 else None,
                ties=[r for r in order if arms[r]["score"]==best])


def _overlap(a,b):
    return sum(max(0,min(y,v)-max(x,u)) for x,y in a for u,v in b)


def resources(w,ev):
    p=[(e["p_start"],e["packed"]) for e in ev[:2]]
    d=[(e["start"],e["released"]) for e in ev]
    wire=[(e["sent"],e["received"]) for e in ev[:2]]
    held=[(e["slot"],e["released"]) for e in ev[:2]]
    both=_overlap(held[:1],held[1:])
    sizes=list(map(size,w["kv"]))
    def total(intervals):return sum(y-x for x,y in intervals)
    return dict(p_ns=total(p),d_ns=total(d),wire_ns=total(wire),wire_bytes=sum(sizes),
                p_compute_ns=sum(e["p_done"]-e["p_start"] for e in ev[:2]),
                pack_ns=sum(e["packed"]-e["p_done"] for e in ev[:2]),
                rx_alloc_bytes=w["slots"]*max(sizes),
                slot_ns=total(held),slot_peak=1+int(both>0),
                staging_peak_bytes=sum(sizes) if both else max(sizes),
                slot_wait_ns=sum(e["slot_wait"] for e in ev[:2]),
                submit_ns=sum(e["slot"]-e["packed"]-e["slot_wait"] for e in ev[:2]),
                d_queue_ns=sum(e["wait"] for e in ev),pd_overlap_ns=_overlap(p,d),
                pw_overlap_ns=_overlap(p,wire),dw_overlap_ns=_overlap(d,wire),
                drain_ns=max(y for x,y in d))


def execute(w,pricing,rule,unbounded=False):
    """A second transfer depends on the first D release with one slot."""
    if rule not in (*RULES,"serial"):raise ValueError("unknown online rule")
    cost,gaps=pricing
    a,b=w["p_order"]
    events=[{}, {}, dict(received=w["local_at"])]
    def source(i,t,slot_ready):
        q=cost[i]
        enqueued=t+q["reset"]
        draft=enqueued+q["prefill"]
        done=draft+q["p_tail"]
        packed=done+q["pack"]
        elapsed=max(0,slot_ready-packed)
        slot=packed+elapsed+gaps["submit"]
        sent=slot+q["header"]
        events[i]=dict(p_start=t,p_enqueued=enqueued,p_first=draft,p_done=done,packed=packed,
                       slot_wait=elapsed,slot=slot,
                       sent=sent,received=sent+q["transfer"])
        return packed+gaps["next"]

    pfree=source(a,gaps["epoch"],0)
    if rule!="serial" and (w["slots"]==2 or unbounded):
        source(b,pfree,0)
    order=[]
    left={0,1,2}
    free=0
    while left:
        if rule=="serial":
            i=(a,b,2)[len(order)]
        elif rule=="long" and 1 in left:
            # Waiting for long cannot keep the first receive slot occupied forever.
            i=0 if w["slots"]==1 and a==0 and 0 in left else 1
        else:
            available=[j for j in left if "received" in events[j]]
            free=max(free,min(events[j]["received"] for j in available))
            if rule=="urgent" and 1 in available and events[1]["received"]<=free:
                i=1
            else:
                i=min(available,key=lambda j:(events[j]["received"],j))
        event=events[i]
        q=cost[i]
        rx=event["received"]
        if i==2:
            start=max(free,rx)+gaps["local_start"]
            first=start+q["first"]
            end=first+q["decode"]
            event.update(start=start,wait=start-rx,first=first,finish=end,released=end+q["release"])
        else:
            values={"status":"priced",**{k+"_ns":v for k,v in q.items()}}
            event.update(timeline(values,event["sent"],max(free,rx)+gaps["dispatch"],rx))
        free=event["released"]
        order.append(i)
        left.remove(i)
        if i==a and not events[b]:
            source(b,free+gaps["restart"] if rule=="serial" else pfree,free)
    r=resources(w,events)
    if not unbounded and r["slot_peak"]>w["slots"]:
        raise ValueError("receive slot ownership violation")
    return dict(order=order,events=events,resources=r,**score(w,events))


def predict(clock,window,mode="staged"):
    q=prices(clock,window,mode)
    arms={rule:execute(window,q,rule,mode=="unbounded") for rule in RULES}
    if mode=="staged":arms["serial"]=execute(window,q,"serial")
    return dict(arms=arms,**rank(arms))
