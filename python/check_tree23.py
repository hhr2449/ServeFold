"""Audit the release order of a completed J1 replay against an independent parent graph."""
import argparse
from collections import Counter
import csv
from itertools import zip_longest
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
from parents23 import graph, rows
from j1_23 import BINARY, pack_tree, tree_tables
from workload import digest, inspect


def names(path,n):
    labels = [None]*n
    for r in rows(path):
        i = int(r["id"])
        if not 0<=i<n or labels[i] is not None or not r["external_id"]:
            raise ValueError(f"{path}: expected one nonempty external ID per row")
        labels[i] = r["external_id"]
    if None in labels or len(set(labels))!=n:
        raise ValueError(f"{path}: expected a complete one-to-one mapping")
    return labels


def read_replay(folder,labels,origin):
    n = len(labels)
    physical = {k:i for i,k in enumerate(labels)}
    ids = folder/"ids.csv"
    order = names(ids,n) if ids.is_file() else labels
    if physical.keys()!=set(order):
        raise ValueError("replay and tree have different external IDs")
    mapping = {i:physical[key] for i,key in enumerate(order)}
    req = [None]*n
    for r in rows(folder/"requests.csv"):
        local = int(r["id"])
        i = mapping[local]
        sent,end = int(r["dispatch_ns"]),int(r["finish_ns"])
        status = r["status"]
        if (req[i] is not None or status not in ("ok","cancelled","capacity","blocked_parent")
                or end<0 or sent< -1 or (sent>=0 and (sent!=int(r["arrival_ns"]) or end<sent))):
            raise ValueError(f"invalid J1 request at replay id {local}")
        req[i] = local,status,sent+origin if sent>=0 else -1,end+origin
    if None in req:
        raise ValueError("include every tree row, even undispatched requests")
    observed,seen = [],set()
    for d in rows(folder/"decisions.csv"):
        i = mapping[int(d["id"])]
        t = int(d["send_ns"])+origin
        if (int(d["dispatch_id"])!=len(observed) or i in seen or t!=req[i][2] or t<0
                or (observed and t<observed[-1][0])):
            raise ValueError(f"inconsistent dispatch ledger at position {len(observed)}")
        observed.append((t,i))
        seen.add(i)
    if len(seen)!=sum(x[2]>=0 for x in req):
        raise ValueError("dispatch ledger missing a sent request")
    cancellations,blocked = {},{}
    if any(x[1] in ("cancelled","blocked_parent") for x in req):
        for ev in rows(folder/"events.csv"):
            if ev["kind"]=="cancel":
                cancellations[mapping[int(ev["id"])]] = int(ev["time_ns"])+origin
            elif ev["kind"]=="blocked_parent":
                blocked[mapping[int(ev["id"])]] = mapping[int(ev["cause"])]
        for i,(_,status,_,end) in enumerate(req):
            if status=="cancelled" and (i not in cancellations or cancellations[i]>end):
                raise ValueError(f"missing cancellation event for tree row {i}")
            if status=="blocked_parent" and i not in blocked:
                raise ValueError(f"missing failed-parent event for tree row {i}")
    return req,observed,cancellations,blocked


def audit(trace,req,observed,labels,output,cancellations,blocked):
    wanted,counts = [],Counter()
    mismatch = []
    complete = all(r[1]=="ok" for r in req)
    with output.open("w",newline="",encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id","external_id","replay_id","tree","floor_ns","parents","critical_parent",
                    "delay_ns","failed_parent","required_ns","sent_ns","sent_minus_required_ns","status","check"])
        for i,(tree,floor,edges) in enumerate(graph(trace)):
            local,status,sent,end = req[i]
            stop = cancellations.get(i)
            if stop is not None and stop<floor:
                raise ValueError(f"cancellation before external floor at tree row {i}")
            bad = min(((req[p][3],p) for p,d in edges if req[p][1]!="ok"),default=None)
            required,parent,delay,failed = -1,-1,0,-1
            if bad is not None:
                when,failed = bad
                if sent>=0:
                    check = "sent_without_success"
                elif status=="cancelled" and stop<=when and end==stop:
                    check = "cancelled_before_release"
                    failed = -1
                elif (status=="blocked_parent" and end==when and
                      any(p==blocked[i] and req[p][1]!="ok" and req[p][3]==when for p,d in edges)):
                    failed = blocked[i]
                    check = "blocked"
                else:
                    check = "wrong_terminal"
            else:
                gate,neg,lag = max([(floor,-i-1,0)]+[(req[p][3]+d,-p,d) for p,d in edges])
                if stop is not None and stop<=gate:
                    check = ("sent_despite_cancel" if sent>=0 else
                             "cancelled_before_release" if end==stop else "wrong_terminal")
                else:
                    required,parent,delay = gate,(-1 if neg==-i-1 else -neg),lag
                    wanted.append((gate,i))
                    if sent<0:
                        check = "missing"
                    elif status=="blocked_parent" or (stop is not None and sent>=stop):
                        check = "wrong_terminal"
                    else:
                        check = "early" if sent<gate else "late" if sent>gate else "on_time"
            delta = sent-required if min(sent,required)>=0 else ""
            w.writerow([i,labels[i],local,tree,floor,len(edges),parent,delay,failed,required,sent,delta,status,check])
            counts[check] += 1
            if check not in ("blocked","cancelled_before_release","on_time"):
                mismatch.append(i)
    wanted.sort()
    def point(pair):
        if pair is not None:
            t,i = pair
            return dict(time_ns=t,id=i,external_id=labels[i])
    split = None
    for k,(a,b) in enumerate(zip_longest(observed,wanted)):
        if a!=b:
            split = dict(dispatch_id=k,from_ns=min(x[0] for x in (a,b) if x is not None),
                         recorded=point(a),expected=point(b),
                         order_only=not mismatch)
            break
    verdict = "replay" if split or mismatch else "consistent" if complete else "incomplete"
    return dict(verdict=verdict,all_completed=complete,requests=len(req),sent=len(observed),
                counts=dict(counts),row_mismatches=mismatch,first_dispatch_difference=split)


def run(tree,replay,out,ids=None,origin_ns=0):
    tree,replay,out = map(Path,(tree,replay,out))
    if out.exists():
        raise FileExistsError(out)
    if origin_ns<0:
        raise ValueError("origin_ns must be nonnegative")
    out.parent.mkdir(exist_ok=True,parents=True)
    with TemporaryDirectory(dir=out.parent) as tmp:
        work = Path(tmp)
        src = tree
        if tree.suffix==".txt":
            src = work/"tree.kvt"
            pack_tree(tree,src)
        meta = inspect(src)
        if not meta["tree_rows"] or not meta["apc"]:
            raise ValueError("supply an APC tree, not the flattened workload")
        n = meta["requests"]
        labels = names(Path(ids),n) if ids else list(map(str,range(n)))
        req,observed,cancellations,blocked = read_replay(replay,labels,origin_ns)
        folder = work/"audit"
        folder.mkdir()
        report = audit(src,req,observed,labels,folder/"barriers.csv",cancellations,blocked)
        files = dict(tree=tree,kvt=src,requests=replay/"requests.csv",decisions=replay/"decisions.csv")
        if cancellations or blocked:
            files["events"] = replay/"events.csv"
        if ids:
            files["tree_ids"] = Path(ids)
        if (replay/"ids.csv").is_file():
            files["replay_ids"] = replay/"ids.csv"
        identity = replay/"identity.json"
        same_ids = all(r[0]==i for i,r in enumerate(req))
        native = False
        if identity.is_file():
            files["identity"] = identity
            info = json.loads(identity.read_bytes())
            if info.get("arrivals") in ("parents","frozen"):
                if info["trace"]!=digest(src):
                    raise ValueError("recorded J1 tree identity does not match the supplied tree")
                if "tree_tables" in info:
                    if info["tree_tables"]!=tree_tables(replay) or info["arrivals_sha256"]!=digest(replay/"arrivals.csv"):
                        raise ValueError("tree replay table changed since execution")
                    native = same_ids and origin_ns==0 and BINARY.is_file() and info["binary"]==digest(BINARY)
        # A relabeling may preserve dispatch order but change simultaneous link
        # completions, source unpins and hence eviction. It cannot certify reuse.
        if not native and report["verdict"]=="consistent":
            report["verdict"] = "barriers_only"
        report.update(same_physical_ids=same_ids,scope="native_tree" if native else "barriers_only",
                      reusable=report["verdict"]=="consistent")
        report.update(origin_ns=origin_ns,sha256={k:digest(p) for k,p in files.items()})
        (folder/"summary.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
        folder.rename(out)
    return report


def cli(argv):
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("tree","replay","out"):
        p.add_argument(key,type=Path)
    p.add_argument("--ids",type=Path,help="id,external_id in tree row order")
    p.add_argument("--origin-ns",type=int,default=0,help="add this offset to recorded replay times")
    print(json.dumps(run(**vars(p.parse_args(argv))),indent=2))


if __name__=="__main__":
    cli(None)
