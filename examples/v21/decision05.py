"""Offline G05 policy reconstruction from a G04 pair and C28 full-detail logs."""
from collections import defaultdict, deque
from dataclasses import asdict, dataclass
from struct import pack

from pair_select import need
from study import part_file, rows


@dataclass(frozen=True)
class View:
    dispatch_id: int
    id: int
    attempt: int
    send_ns: int
    sample_ns: int
    prompt: int
    tenant: int
    model: int
    offered: tuple  # (global P, visible count), in callback order


def rank(role, tails, view):
    """No actual worker, terminal, true occupancy, unreported releases or future rows."""
    stale = role == "residual" and view.sample_ns < view.send_ns
    return sorted((n, max(0,tails[p]-view.send_ns) if stale and n else 0, p)
                  for p,n in view.offered)


def assigned(role, tails, view, actual):
    if role == "least":
        return tails
    new = list(tails)
    for p,n in view.offered:
        if not n:
            new[p] = 0
    price = (view.prompt**2 + view.prompt) // 2
    new[actual] = min((1<<63)-1, max(view.send_ns,new[actual])+price)
    return tuple(new)


def verify_checkpoint(path, view, role, tails, last, live, visible, pending, period, delay):
    """cut.txt is emitted before choose(), including its report consumption."""
    j = view.dispatch_id
    image = b"G05" + bytes((1,2,int(role=="least"),0,0)) + pack("<5Q",j,*last,*tails)
    with part_file(path,"cut").with_suffix(".txt").open(encoding="ascii") as src:
        need(next(src).split() == ["pending",str(view.id),str(view.attempt),str(j),str(view.send_ns)],
             "cut time or identity differs")
        routing = next(line for line in src if line.startswith("routing "))
        need(tuple(map(int,routing.split()[1:])) == (j,period,delay), "wrong router clock at cut")
        for p in range(2):
            need(next(src).split() == ["worker",str(p),str(live[p]),str(visible[p]),"0"],
                 f"wrong P{p} occupancy or draining state at cut")
        for at,p,_ in pending:
            need(next(src).split() == ["report",str(at),str(p),"1"], "lost or reordered report at cut")
        need(next(src).startswith("queries,"), "extra report or missing routing counters at cut")
        size = next(line for line in src if line.startswith("plugin "))
        need(size.split()==["plugin",str(len(image))] and bytes(map(int,next(src).split()))==image,
             "wrong plugin state at cut")
    return dict(before_dispatch=j,last_send_sample_ns=last,tail_ns=tails,live=tuple(live),
                visible=tuple(visible),queued=list(pending),plugin_hex=image.hex())


def replay(path, attempts, side, role, period, delay, cut):
    """Independent host clock and policy. All joins with outcomes are retrospective."""
    arm = {a[side]["dispatch_id"]:a[side] for a in attempts if a[side] is not None}
    pool = defaultdict(list)
    for row in rows(path,"pool"):
        pool[int(row["dispatch_id"])].append(tuple(int(row[k]) for k in
                                             ("worker","unfinished","tenant","model")))
    need(pool.keys()==arm.keys(), "pool does not cover this arm")
    dispatches, choices = iter(rows(path,"dispatches")), iter(rows(path,"decisions"))
    owners, result, pending = {}, [], deque()
    visible, live = [0,0], [0,0]
    tails, last = (0,0), (0,0)
    at = 0
    checkpoint = None
    for seq,event in enumerate(rows(path,"timeline")):
        need(int(event["seq"])==seq, "incomplete or reordered timeline")
        if event["event"] not in ("dispatch","unlock"):
            continue
        j,i,a,t,p = (int(event[k]) for k in ("dispatch_id","id","attempt","time_ns","p"))
        need(t>=at and p in (0,1), f"invalid event time or worker at seq {seq}")
        at = t
        if event["event"]=="unlock":
            need(owners.pop(j,None)==(i,a,p), f"premature, duplicate or wrong unlock for {j}")
            result[j]["audit_only"]["unlock_ns"] = t
            live[p] -= 1
            if period or delay:
                pending.append((t,p,j))
            else:
                visible[p] -= 1
            continue

        need(j==len(result) and j in arm, f"wrong dispatch order at seq {seq}")
        row, decision = next(dispatches), next(choices)
        for log,field in ((row,"arrival_ns"),(decision,"send_ns")):
            need(tuple(int(log[k]) for k in ("dispatch_id","id","attempt",field))==(j,i,a,t),
                 f"dispatch identity or time mismatch at {j}")
        offered = tuple((w,n) for w,n,_,_ in pool[j])
        # G03 emits a symmetric two-P cluster without drains or tenant filters.
        need(sorted(w for w,_ in offered)==[0,1] and len({v[2:] for v in pool[j]})==1,
             f"unexpected G05 domain at {j}")
        sample = max(0,t-delay)
        if period:
            sample -= sample%period
        need(int(decision["sample_ns"])==sample, f"incorrect report watermark at {j}")
        view = View(j,i,a,t,sample,int(row["prompt"]),*pool[j][0][2:],offered)
        if cut is not None and j==cut[0]:
            checkpoint = verify_checkpoint(path,view,role,tails,last,live,visible,pending,period,delay)

        consumed = []
        while pending and pending[0][0] <= sample:
            event_at,w,physical = pending.popleft()
            visible[w] -= 1
            consumed.append((event_at,w,physical))
        need(all(n==visible[w] for w,n in offered), f"pool and reported releases disagree at {j}")
        scores = rank(role,tails,view)
        proposed = scores[0][2]
        need(proposed==int(row["proposed_p"])==int(decision["proposed_instance"]),
             f"{side} {role} proposal differs at {j}")
        # Only now use the assignment. unfinished_before refers to actual P.
        observed = arm[j]
        need((observed["slot"],observed["attempt"],observed["arrival_ns"],observed["proposed"],
              observed["actual"]) == (i,a,t,proposed,p), f"pair disagrees with dispatch {j}")
        need(int(row["actual_p"])==int(decision["actual_instance"])==p and
             int(decision["unfinished_before"])==visible[p], f"wrong actual worker ledger at {j}")
        updated = assigned(role,tails,view,p)
        result.append(dict(key=observed["key"],view=asdict(view),tail_before_ns=tails,rank=scores,
                           proposed=proposed,actual=p,tail_after_ns=updated,
                           audit_only=dict(live=tuple(live),consumed=consumed,
                                           unreported=tuple(visible[w]-live[w] for w in range(2)))))
        tails, last = updated, (t,sample)
        owners[j] = (i,a,p)
        live[p] += 1
        visible[p] += 1
    need(not owners and len(result)==len(arm) and next(choices,None) is None and
         next(dispatches,None) is None, "incomplete dispatch/unlock evidence")
    need((checkpoint is None)==(cut is None), "cut dispatch missing")
    return dict(role=role,decisions=result,checkpoint=checkpoint,before_final_flush=list(pending))
