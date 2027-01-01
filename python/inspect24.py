"""Read one live24 request by original ID or verify all delivered CSV and JSON tables."""
import argparse
import csv
import json
from pathlib import Path
from threading import Lock

from entry24 import digest

ORIGINAL_IDS = {"logical.csv", "comparison.csv", "prefill.csv"}
ID_FIELDS = Lock()
WAIT = ("pending_key", "pinned", "host_locked", "writing", "migration", "loan", "d_slots", "d_step")


def checked_result(folder):
    root = Path(folder)
    receipt = json.loads((root/"receipt24.json").read_bytes())
    if receipt["schema"] != "ServeFold.receipt24/1":
        raise ValueError("expected a live24 receipt produced by the public CLI or SDK")
    local = {p.relative_to(root).as_posix():p for p in root.rglob("*")
             if p.suffix in (".json",".csv") and not p.is_symlink() and p.is_file()}
    if "summary.json" not in receipt["files"] or "config.json" not in receipt["files"]:
        raise ValueError("incomplete live24 receipt")
    for name, expected in receipt["files"].items():
        if name not in local or digest(local[name]) != expected:
            raise ValueError(f"missing or changed result {name}. Restore the original run or rerun live24.")
    summary = json.loads(local["summary.json"].read_bytes())
    if summary["config_sha256"] != receipt["files"]["config.json"]:
        raise ValueError("summary and executed configuration differ")
    if summary.get("schema")=="ServeFold.batch24/1":
        statuses = {name:arm["status"] for name,arm in summary["arms"].items()}
        if statuses!=receipt.get("arms") or summary["status"]!=receipt.get("status"):
            raise ValueError("batch receipt disagrees with recorded outcomes")
        for name,status in statuses.items():
            member = "receipt24.json" if status=="complete" else "failure.json"
            prefix = f"arms/{name}/"
            if prefix+member not in receipt["files"]:
                raise ValueError(f"incomplete batch receipt for {name}")
            if status=="complete":
                child = json.loads(local[prefix+member].read_bytes())
                if any(child[key]!=receipt[key] for key in ("version","source","implementation","native","frontend")):
                    raise ValueError(f"batch and arm build differ for {name}")
                if "summary.json" not in child["files"] or prefix+"summary.json" not in receipt["files"]:
                    raise ValueError(f"missing arm summary for {name}")
                if json.loads(local[prefix+"summary.json"].read_bytes()) != summary["arms"][name]["summary"]:
                    raise ValueError(f"batch and recorded arm summary differ for {name}")
                if child["files"].get("config.json") != summary["arms"][name]["summary"]["config_sha256"]:
                    raise ValueError(f"arm config mismatch for {name}")
                if any(receipt["files"].get(prefix+k)!=v for k,v in child["files"].items()):
                    raise ValueError(f"batch and arm member hashes differ for {name}")
    return receipt, summary


def checked(folder):
    return checked_result(folder)[0]


def verify(folder):
    """Check the retained receipt against its recorded CSV and JSON files."""
    info = checked(folder)
    result = dict(version=info["version"], source=info["source"], checked=len(info["files"]))
    if "arms" in info:
        result.update(status=info["status"],arms=info["arms"])
    return result


def select(path, column, keys):
    if path.name not in ORIGINAL_IDS:
        return matches(path, column, keys)
    # csv's limit belongs to the process. Restrict the change to the user ID tables.
    with ID_FIELDS:
        previous = csv.field_size_limit(2**31-1)
        try:
            return list(matches(path, column, keys))
        finally:
            csv.field_size_limit(previous)


def matches(path, column, keys):
    # Compare string keys before parsing any additional fields. Preserve the user's exact ID.
    with path.open(encoding="utf8", newline="") as f:
        rows = csv.reader(f)
        names = next(rows)
        key = names.index(column)
        for fields in rows:
            if fields[key] in keys:
                yield {k: (int(v) if v.lstrip("-").isdecimal() and not (k in ("id","name","against","freeze_from") and path.name in ORIGINAL_IDS) else v)
                       for k,v in zip(names,fields,strict=True)}


def run(folder, request_id, *, attempt=None, arm=None):
    """Follow all or one of the model attempts for an original string request ID."""
    if not isinstance(request_id, str):
        raise ValueError("request_id must be the original string ID")
    root = Path(folder)
    receipt = checked(root)
    files = receipt["files"]
    arms = sorted(Path(k).parent.as_posix() for k in files if Path(k).name == "logical.csv")
    candidate = None
    if "arms" in receipt:
        arms = ["arms/"+name for name,status in receipt["arms"].items() if status=="complete"]
    if "arms" in receipt and arm is not None:
        name = arm.removeprefix("arms/")
        if name in receipt["arms"]:
            arm = "arms/"+name
            if receipt["arms"][name]!="complete":
                raise ValueError(f"{name} did not complete. See summary.json and {arm}/failure.json.")
            plan = json.loads((root/"config.json").read_bytes())
            candidate = next(r for r in plan["candidates"] if r["name"]==name)
    if arm is None:
        arm = "."
    if arm not in arms:
        raise ValueError(f"choose a recorded --arm from {arms}")

    def path(name):
        relative = Path(arm) / name
        if relative.as_posix() not in files:
            raise ValueError(f"receipt does not cover {relative}")
        return root / relative

    def rows(name, column, keys):
        return list(select(path(name+".csv"), column, {str(k) for k in keys}))

    config = json.loads(path("config.json").read_bytes())
    by_id = {node["id"]: node for node in config["requests"]}
    if request_id not in by_id:
        raise ValueError(f"no request with id {request_id!r} in {arm}")
    request = by_id[request_id]
    original = request
    anchor = candidate.get("freeze_from") if candidate else None
    if anchor:
        original = next(r for r in plan["base"]["requests"] if r["id"]==request_id)
    if arm == "frozen":
        if "config.json" not in files or "comparison.csv" not in files:
            raise ValueError("missing original comparison inputs")
        graph = json.loads((root/"config.json").read_bytes())
        original = next(r for r in graph["requests"] if r["id"] == request_id)
    edges = {edge["id"]:edge.get("lag_ns",0) for edge in original.get("parents", [])}
    logical = {r["id"]:r for r in rows("logical", "id", [request_id,*edges])}
    user = logical[request_id]
    row = user["row"]
    if config["requests"][row]["id"] != request_id:
        raise ValueError("logical row does not match the recorded input ID")
    parents = []
    gate = dict(floor_ns=original.get("floor_ns",0), parents=parents)
    barriers = {}
    if anchor or arm=="frozen":
        if "comparison.csv" not in files:
            raise ValueError("missing frozen comparison")
        barriers = {r["id"]:r for r in select(root/"comparison.csv","id",{request_id,*edges})
                    if not anchor or r["name"]==candidate["name"]}
        expected = barriers[request_id]
        gate.update(required_ns=expected["frozen_required_ns"], barrier=expected["frozen_barrier"])
        if anchor:
            gate["freeze_from"] = anchor
    for key, lag in edges.items():
        r = logical[key]
        blocked = barriers and barriers[key]["frozen_barrier"]=="blocked"
        bound = r["end_ns"]+lag if r["result"]=="success" and not blocked else None
        parents.append(dict(id=key, result=r["result"], end_ns=r["end_ns"], lag_ns=lag, bound_ns=bound))
    observation = config.get("observability","full")
    lean = observation=="requests"
    identities = rows("dispatch" if lean else "identity","id",[row])
    if attempt is not None:
        identities = [r for r in identities if r["attempt"] == attempt]
        if not identities:
            raise ValueError(f"request {request_id!r} has no dispatched attempt {attempt}")
    lookup = {i["dispatch_id"]:dict(identity=i, visible=[], events=[], reservations=[], tools=[],
                                    commands=[], service=[], slices=[], grants=[]) for i in identities}
    compact = observation == "compact"
    if lean and lookup:
        lookup = {r["dispatch_id"]:dict(identity={k:r[k] for k in ("dispatch_id","id","attempt")},
                                        dispatch=r,tools=[]) for r in identities}
        for table in ("attempts","models"):
            for r in rows(table,"dispatch_id",lookup):
                item = lookup[r["dispatch_id"]]
                if r["id"]!=row or r["attempt"]!=item["identity"]["attempt"]:
                    raise ValueError(f"{table}: inconsistent dispatch identity")
                if table=="models":
                    item[table]=r
                else:
                    item["physical"]=r
                    spans = {"p_queue_ns":("arrival","admit"), "d_reserve_ns":("select","reserve"),
                             "p_hold_ns":("admit","unlock"), "decoder_queue_ns":("ready","decode")}
                    item["intervals"] = {k:r[b+"_ns"]-r[a+"_ns"] for k,(a,b) in spans.items()
                                         if 0 <= r[a+"_ns"] <= r[b+"_ns"]}
        if any("physical" not in x for x in lookup.values()):
            raise ValueError("missing physical attempt")
    elif lookup:
        for table in ("dispatch","models","visible"):
            for r in rows(table,"dispatch_id",lookup):
                item = lookup[r["dispatch_id"]]
                if table=="visible":
                    item["visible"].append(r)
                else:
                    if r["id"]!=row or r["attempt"]!=item["identity"]["attempt"]:
                        raise ValueError(f"{table}: inconsistent dispatch identity")
                    item[table]=r
        if compact:
            for item in lookup.values():
                for key in ("service","slices","grants"):
                    del item[key]
            for r in rows("work","id",lookup):
                lookup[r["id"]]["work"]=r
        for table in ("requests","cancelled","events","reservations","commands") + (() if compact else ("grants",)):
            for r in rows(table,"id",lookup):
                item = lookup[r["id"]]
                if table in ("requests","cancelled"):
                    item["terminal"]=r
                    if table=="requests":
                        spans = {"p_queue_ns":("arrival","admit"),"d_reserve_ns":("first","reserve"),
                                 "decoder_queue_ns":("ready","decode")}
                        item["intervals"]={name:r[b+"_ns"]-r[a+"_ns"] for name,(a,b) in spans.items()
                                           if 0 <= r[a+"_ns"] <= r[b+"_ns"]}
                    else:
                        item["cancel_to_release_ns"]=r["released_ns"]-r["cancel_ns"]
                else:
                    if table=="events" and r["event"]=="wait":
                        r["reason"]=WAIT[r["value"]]
                    item[table].append(r)
        if (Path(arm)/"source.csv").as_posix() in files:
            for src in rows("source","id",lookup):
                item = lookup[src["id"]]
                item["source"] = src
                intervals = item.setdefault("intervals",{})
                if src["admit_ns"]>=0:
                    intervals["p_queue_ns"] = src["admit_ns"]-item["dispatch"]["arrival_ns"]
                    intervals["p_hold_ns"] = src["unlock_ns"]-src["admit_ns"]
                if 0 <= src["select_ns"] <= src["reserve_ns"]:
                    intervals["d_reserve_ns"] = src["reserve_ns"]-src["select_ns"]
        if config.get("prefill_cache"):
            for r in rows("prefill","dispatch_id",lookup):
                if r["id"]!=request_id or r["row"]!=row:
                    raise ValueError("prefill row disagrees with dispatch history")
                lookup[r["dispatch_id"]]["prefill"] = r
            for item in lookup.values():
                item["cache_events"]=[]
            for r in rows("prefill_cache","id",lookup):
                lookup[r["id"]]["cache_events"].append(r)
        if config.get("prefill_coalesce"):
            for item in lookup.values():
                item.update(batch_in=[],batch_out=[])
            incoming = rows("batch_share","id",lookup)
            outgoing = rows("batch_share","producer",lookup)
            peers = {r["producer"] for r in incoming} | {r["id"] for r in outgoing}
            if peers:
                refs = {r["dispatch_id"]:dict(id=r["id"],attempt=r["attempt"])
                        for r in rows("prefill","dispatch_id",peers)}
                for r in incoming:
                    lookup[r["id"]]["batch_in"].append(dict(r,peer=refs[r["producer"]]))
                for r in outgoing:
                    lookup[r["producer"]]["batch_out"].append(dict(r,peer=refs[r["id"]]))
        if config.get("route")=="resident":
            for item in lookup.values():
                item["resident"]=[]
                item["owned_notifications"]=[]
            for r in rows("resident","dispatch_id",lookup):
                lookup[r["dispatch_id"]]["resident"].append(r)
            for r in rows("resident_events","owner_dispatch_id",lookup):
                lookup[r["owner_dispatch_id"]]["owned_notifications"].append(r)
        serials = {r["serial"]: item for item in lookup.values() for r in item["commands"]}
        if config.get("d_reservation") in ("step","poll"):
            for item in lookup.values():
                item["acknowledged"]=[]
            for r in rows("acknowledged","serial",serials):
                item = serials[r["serial"]]
                if r["id"]!=item["identity"]["dispatch_id"]:
                    raise ValueError("acknowledgement belongs to a different dispatch")
                item["acknowledged"].append(dict(r,wait_ns=r["ack_ns"]-r["received_ns"]))
        if config.get("p_release")=="step":
            for item in lookup.values():
                item["source_ack"]=[]
            for r in rows("source_ack","serial",serials):
                item = serials[r["serial"]]
                if r["id"]!=item["identity"]["dispatch_id"]:
                    raise ValueError("source acknowledgement belongs to a different dispatch")
                item["source_ack"].append(dict(r,wait_ns=r["unlock_ns"]-r["ack_ns"]))
        if serials and not compact:
            for table in ("service","slices"):
                for r in rows(table,"serial",serials):
                    serials[r["serial"]][table].append(r)
    if lookup:
        if (Path(arm)/"charges.csv").as_posix() in files:
            for item in lookup.values():
                item["individual_charges"]=[]
            for r in rows("charges","id",lookup):
                lookup[r["id"]]["individual_charges"].append(r)
        tried = {item["identity"]["attempt"]:item for item in lookup.values()}
        for r in rows("tools","id",[row]):
            if r["attempt"] in tried:
                tried[r["attempt"]]["tools"].append(r)
    return dict(version=receipt["version"], source=receipt["source"], implementation=receipt.get("implementation","plain"), arm=arm, logical=user,
                floor_ns=request.get("floor_ns",0), parents=[] if arm=="frozen" or anchor else parents,
                original_graph=gate, slo=config.get("slo"), observability=observation,
                attempts=list(lookup.values()))


def cli(argv):
    parser = argparse.ArgumentParser(prog="servefold inspect24", description=__doc__, allow_abbrev=False)
    parser.add_argument("folder",type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--id",help="original string ID in config.json")
    group.add_argument("--verify",action="store_true",help="verify the recorded CSV and JSON files")
    parser.add_argument("--attempt",type=int,help="zero-based model attempt")
    parser.add_argument("--arm",help="subdirectory of the selected arm of a comparison")
    a=parser.parse_args(argv)
    if a.verify and (a.attempt is not None or a.arm is not None):
        parser.error("--attempt and --arm require --id")
    result = verify(a.folder) if a.verify else run(a.folder,a.id,attempt=a.attempt,arm=a.arm)
    print(json.dumps(result,indent=2,ensure_ascii=False))
