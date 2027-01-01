"""Check request identity, score joint deadlines and locate counterfactual changes."""
import csv
from itertools import zip_longest
from pathlib import Path

from api18 import load


def rows(path):
    with Path(path).open(encoding="utf8",newline="") as f:
        yield from csv.DictReader(f)


def scored(folder, ids, slo):
    """Use all planned requests, including failures. Native rows are in stable ID order."""
    speed = load(ids.parent/"manifest.json").get("speed",1)
    for i, (person,r) in enumerate(zip(rows(ids),rows(folder/"requests.csv"),strict=True)):
        if int(person["id"]) != i or int(r["id"]) != i:
            raise ValueError(f"{folder}: ID mismatch at request {i}")
        origin = int(person["source_arrival_ns"])
        if i == 0:
            base = origin
        arrival,first,end = (int(r[k]) for k in ("arrival_ns","first_ns","finish_ns"))
        if (origin-base)//speed != arrival:
            raise ValueError(f"{folder}: request {i} arrival differs from the source")
        ok = r["status"] == "ok"
        if ok and not (arrival <= first <= end and int(r["ttft_ns"]) == first-arrival):
            raise ValueError(f"{folder}: inconsistent timestamps for request {i}")
        early = ok and first-arrival <= slo["ttft_ns"]
        late = ok and end-arrival <= slo["e2e_ns"]
        yield dict(id=i, external_id=person["external_id"], source_row=int(person["source_row"]),
                   arrival_ns=arrival, instance=int(r["instance"]), status=r["status"],
                   ttft_ns=first-arrival if ok else None, e2e_ns=end-arrival if ok else None,
                   ttft_ok=early, e2e_ok=late, joint=early and late,
                   hit_tokens=int(r["hit_tokens"]), remote_tokens=int(r["remote_tokens"]),
                   computed=int(r["computed"]), preemptions=int(r["preemptions"]))


def evaluate(folder, ids, slo, candidate):
    m = load(folder/"summary.json")
    n = good = first = last = completed = 0
    for r in scored(folder, ids, slo):
        n += 1
        completed += r["status"] == "ok"
        good += r["joint"]
        first += r["ttft_ok"]
        last += r["e2e_ok"]
    if (n,completed) != (m["requests"],m["completed"]) or completed+m["cancelled"]+m["failed"] != n:
        raise ValueError(f"{folder}: request accounting disagrees with the native summary")
    needed = (n*slo["required_percent"]+99)//100
    replicas = candidate["pool"]["instances"]
    return dict(candidate=candidate["name"], requests=n, needed=needed,
                ttft_good=first, e2e_good=last, good=good, separate=min(first,last)>=needed,
                slo_met=good>=needed, feasible=good>=needed and completed==n,
                excluded_by=(["incomplete"] if completed<n else [])+(["joint_slo"] if good<needed else []),
                replicas=replicas, gpu_ns=replicas*m["drained_ns"],
                **{k:m[k] for k in ("completed","cancelled","failed","drained_ns","hit_tokens",
                                     "computed","remote_tokens","preemptions","transfers","paid_bytes")})


def select(cells):
    """Minimize allocated replica time. Retain equal minima, lock by declared order."""
    best = min((r["gpu_ns"] for r in cells if r["feasible"]),default=None)
    ties = [r["candidate"] for r in cells if r["feasible"] and r["gpu_ns"] == best]
    return dict(status="infeasible" if not ties else "tie" if len(ties)>1 else "selected",
                selected=ties[0] if ties else None, ties=ties, gpu_ns=best)


def transfer(lock, cells):
    chosen = lock["selected"]
    best = select(cells)
    if chosen is None:
        return dict(state="miss" if best["selected"] else "both_infeasible", candidate=None)
    row = next(r for r in cells if r["candidate"] == chosen)
    return dict(state="pass" if row["feasible"] else "unsafe", candidate=chosen,
                extra_gpu_ns=row["gpu_ns"]-best["gpu_ns"] if row["feasible"] else None,
                good=row["good"], needed=row["needed"])


def first_difference(a,b):
    for i,(left,right) in enumerate(zip_longest(rows(a), rows(b))):
        if left != right:
            return dict(index=i, original=left, alternate=right)
    return None


def original_instance(folder, point):
    for r in rows(folder/"cells"/point["candidate"]/"decisions.csv"):
        if int(r["id"]) == point["id"]:
            return int(r["actual_instance"])
    raise ValueError("intervention target was not dispatched")


def verify_identity(folder, point, original, control):
    # An identical assignment must change only the action annotation.
    for name,sha in original["files"].items():
        if name not in ("identity.json","decisions.csv") and control["files"][name] != sha:
            raise ValueError(f"identity override changed {name}")
    src = folder/"cells"/point["candidate"]/"decisions.csv"
    for a,b in zip(rows(src),rows(folder/"same/decisions.csv"),strict=True):
        if int(a["id"]) == point["id"]:
            a["action"] = "override"
        if a != b:
            raise ValueError(f"identity override changed dispatch {a['dispatch_id']}")


def compare(folder, target, candidate, slo):
    original = folder/"cells"/candidate["name"]
    alternate = folder/"alternate"
    ids = folder/"input/ids.csv"
    left = scored(original,ids,slo)
    right = scored(alternate,ids,slo)
    count = rerouted = new_miss = recovered = earlier = 0
    first_earlier = None
    with (folder/"impact.csv").open("w",encoding="utf8",newline="") as f:
        for before,after in zip(left,right,strict=True):
            change = "recovered" if after["joint"] and not before["joint"] else (
                     "new_miss" if before["joint"] and not after["joint"] else "none")
            affected_earlier = before["id"] < target["id"] and before != after
            if affected_earlier:
                earlier += 1
                if first_earlier is None:
                    first_earlier = dict(original=before, alternate=after)
            count += before != after
            rerouted += before["instance"] != after["instance"]
            new_miss += change == "new_miss"
            recovered += change == "recovered"
            point = before["id"] == target["id"]
            if point:
                if after["instance"] != target["instance"] or before["external_id"] != target["external_id"]:
                    raise ValueError("target does not match the intervention")
                moved = dict(target, original_instance=before["instance"])
            row = dict(id=before["id"],external_id=before["external_id"],source_row=before["source_row"],
                       target=point, crossing=change, changed=before!=after, earlier_dispatch_affected=affected_earlier)
            for k in ("status","instance","ttft_ns","e2e_ns","joint","hit_tokens","remote_tokens","computed","preemptions"):
                row["from_"+k],row["to_"+k] = before[k], after[k]
            if before["id"] == 0:
                writer = csv.DictWriter(f,fieldnames=list(row))
                writer.writeheader()
            writer.writerow(row)
    dispatch = first_difference(original/"decisions.csv",alternate/"decisions.csv")
    event = first_difference(original/"events.csv",alternate/"events.csv")
    action_changed = moved["original_instance"] != moved["instance"]
    if action_changed:
        if (not event or any(event[k]["kind"] != "dispatch" or int(event[k]["id"]) != target["id"]
                             for k in ("original","alternate"))):
            raise ValueError("resource history differs before the intervention")
    elif event or count:
        raise ValueError("unchanged dispatch changed the resource history or request outcomes")
    if dispatch is None or int(dispatch["original"]["id"]) != target["id"]:
        raise ValueError("first dispatch difference precedes the intervention")
    return dict(target=moved, changed=count, rerouted=rerouted, recovered=recovered, new_miss=new_miss,
                earlier_dispatched_affected=earlier, first_earlier_affected=first_earlier,
                first_dispatch=dispatch, first_event=event, identity_check="passed", moved=action_changed,
                equal_events_before=event["index"] if event else None,
                outcome=evaluate(alternate, ids, slo, candidate))
