"""Index request-level evidence and compare two executions by (id, attempt)."""
import argparse
from contextlib import closing
import csv
from decimal import InvalidOperation
from itertools import zip_longest
import json
from pathlib import Path
import sqlite3
import time

from api18 import load, save
from workload import digest, integer_ns


SCHEMA = """
CREATE TABLE requests (
  side INTEGER, id INTEGER, attempt INTEGER, status TEXT, instance INTEGER, send_ns INTEGER,
  admit_ns INTEGER, first_ns INTEGER, finish_ns INTEGER, hit_tokens INTEGER,
  preempt INTEGER, computed INTEGER, decode_instance INTEGER, host_pages INTEGER,
  transfer_pages INTEGER, hit_pages INTEGER, pd_pages INTEGER, outside_length INTEGER,
  PRIMARY KEY(side,id,attempt)
) WITHOUT ROWID;
CREATE TABLE decisions (
  side INTEGER, id INTEGER, attempt INTEGER, dispatch_id INTEGER, send_ns INTEGER, sample_ns INTEGER,
  proposed INTEGER, actual INTEGER, action TEXT, visible_pages INTEGER, unfinished INTEGER,
  worker_view TEXT, PRIMARY KEY(side,id,attempt), UNIQUE(side,dispatch_id)
) WITHOUT ROWID;
CREATE TABLE events (
  side INTEGER, event_id INTEGER, time_ns INTEGER, seq INTEGER, kind TEXT, id INTEGER,
  attempt INTEGER, resource TEXT, amount TEXT, unit TEXT, cause TEXT, state TEXT,
  source TEXT, phase INTEGER, PRIMARY KEY(side,source,event_id)
) WITHOUT ROWID;
"""
PAIR = """
CREATE TABLE impact AS
WITH keys AS (
  SELECT id, attempt FROM requests WHERE side=0
  UNION SELECT id, attempt FROM requests WHERE side=1
), results AS (
  SELECT k.id,k.attempt, a.status AS before_status, b.status AS after_status,
         a.instance AS before_instance,b.instance AS after_instance,
         a.send_ns AS before_send_ns,b.send_ns AS after_send_ns,
         a.first_ns-a.send_ns AS before_ttft_ns, b.first_ns-b.send_ns AS after_ttft_ns,
         a.finish_ns-a.send_ns AS before_e2e_ns, b.finish_ns-b.send_ns AS after_e2e_ns,
         CASE WHEN a.id IS NULL THEN 'added'
              WHEN b.id IS NULL THEN 'missing'
              WHEN a.status<>'complete' OR b.status<>'complete' THEN 'incomplete'
              ELSE 'paired' END AS presence
  FROM keys k
  LEFT JOIN requests a ON a.side=0 AND a.id=k.id AND a.attempt=k.attempt
  LEFT JOIN requests b ON b.side=1 AND b.id=k.id AND b.attempt=k.attempt
), measured AS (
  SELECT *,
    CASE WHEN presence='paired' THEN after_ttft_ns-before_ttft_ns END AS delta_ttft_ns,
    CASE WHEN presence='paired' THEN after_e2e_ns-before_e2e_ns END AS delta_e2e_ns,
    CASE WHEN before_status='complete' THEN
        (:ttft IS NULL OR before_ttft_ns<=:ttft) AND (:e2e IS NULL OR before_e2e_ns<=:e2e) END AS before_met,
    CASE WHEN after_status='complete' THEN
        (:ttft IS NULL OR after_ttft_ns<=:ttft) AND (:e2e IS NULL OR after_e2e_ns<=:e2e) END AS after_met
  FROM results
)
SELECT *,
    CASE WHEN presence<>'paired' THEN presence
         WHEN before_met=0 AND after_met=1 THEN 'recovered'
         WHEN before_met=1 AND after_met=0 THEN 'new_miss'
         WHEN before_met=1 THEN 'both_met' ELSE 'both_missed' END AS crossing,
    CASE WHEN presence<>'paired' THEN NULL
         WHEN delta_e2e_ns=0 AND delta_ttft_ns=0 THEN 'unchanged'
         WHEN delta_e2e_ns<=0 AND delta_ttft_ns<=0 THEN 'benefit'
         WHEN delta_e2e_ns>=0 AND delta_ttft_ns>=0 THEN 'harm'
         ELSE 'mixed' END AS effect
FROM measured
"""


def number(row, key):
    value = row.get(key)
    return int(value) if value not in (None, "") else None


def keyed(row):
    i, attempt = int(row["id"]), int(row.get("attempt", 0))
    if min(i, attempt) < 0:
        raise ValueError(f"negative id/attempt {i}/{attempt}")
    return i, attempt


def request(row, mask=None):
    i, attempt = keyed(row)
    status = row.get("status", "complete")
    if status not in ("complete", "failed", "cancelled", "canceled", "timeout", "pending"):
        raise ValueError(f"unsupported request status {status!r}")
    send, admit, first, finish = (number(row, k) for k in ("send", "admit", "first", "finish"))
    if status == "complete" and (None in (send, first, finish) or not 0 <= send <= first <= finish):
        raise ValueError(f"invalid completion times for request {i}")
    if status != "complete":
        first = finish = None
    # PD hit_pages and cluster hit (tokens, cumulative) are distinct measurements.
    return (i, attempt, status, number(row, "instance" if "instance" in row else "p"), send, admit,
            first, finish, number(row, "hit"), number(row, "preempt"), number(row, "computed"),
            number(row, "d"), number(row, "host_pages"), number(row, "transfer_pages"),
            number(row, "hit_pages"), number(row, "pd_pages"),
            (mask[i // 8] >> (i % 8)) & 1 if mask is not None else None)


def single_request(row):
    # Native run records a cancelled finish as -1. Keep any earlier first
    # token as an observation, outside the completed-request SLO population.
    cancel = number(row, "cancel_ns")
    first = number(row, "first")
    if cancel is not None and cancel >= 0:
        row["status"] = "cancelled"
        if int(row["finish"]) >= 0 or int(row["send"]) > cancel or first > cancel:
            raise ValueError("inconsistent cancellation time")
        if int(row["admit"]) < 0:
            row["admit"] = ""
    else:
        cancel = None
    return (*request(row), number(row,"generated"), cancel, first if first >= 0 else None)


def decision(row):
    i, attempt = keyed(row)
    send, sample = int(row["send_ns"]), int(row["sample_ns"])
    if not 0 <= sample <= send:
        raise ValueError(f"sample time outside [0,send_ns] for request {i}")
    legacy = "actual_instance" not in row
    actual = int(row["instance" if legacy else "actual_instance"])
    proposed = number(row, "proposed_instance")
    action = "recorded" if legacy else row["action"]
    if not legacy and (action not in ("policy", "override") or proposed is None or
                       (action == "policy" and proposed != actual)):
        raise ValueError(f"inconsistent action for request {i}")
    return (i, attempt, number(row, "dispatch_id"), send, sample, proposed, actual, action,
            number(row, "visible_prefix_pages"), number(row, "unfinished_before"))


def records(path, transform, side):
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        for row in reader:
            try:
                yield (side, *transform(row))
            except (ValueError, KeyError, TypeError) as exc:
                raise ValueError(f"{path.name}:{reader.line_num}: {exc}") from exc


def actions(side, path, snapshots, workers):
    decisions = records(path, decision, side)
    if snapshots is None:
        for r in decisions:
            yield (*r,None)
        return
    with snapshots.open() as f:
        for r,line in zip(decisions,f,strict=True):
            rid,attempt,dispatch,send,sample,prompt,state = json.loads(line)
            actual = r[7]
            if ((rid,attempt,dispatch,send,sample)!=r[1:6] or len(state)!=workers
                    or not 0<=actual<workers or state[actual]!=[r[10],r[9]]
                    or any(u<0 or not 0<=h<=(prompt-1)//16 for u,h in state)):
                raise ValueError(f"worker views disagree at dispatch {dispatch}")
            yield (*r,json.dumps([prompt,state],separators=(",",":")))


def events(path, side, graph=False, merged=False, lifecycle=False):
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        common = {"event_id", "time_ns", "seq", "kind", "event", "id", "attempt", "resource_id",
                  "resource", "amount", "value", "unit", "cause"}
        extra = [k for k in reader.fieldnames or () if k not in common]
        for pos, r in enumerate(reader):
            state = {k: r[k] for k in extra if r[k] != ""}
            kind = r.get("kind") or r["event"]
            rid = number(r, "id")
            if graph and kind in {"reserve","register","busy","capacity","missing","resident"}:
                state["copy_order"], rid = rid, None
            if lifecycle:
                phase = 2
            elif graph:
                phase = 0 if kind == "register" else 2
            elif merged:
                phase = {"first": 1, "finish": 1, "dispatch": 3, "admit": 4}[kind]
            else:
                phase = 0
            yield (side, int(r.get("event_id", pos)), int(r["time_ns"]), number(r, "seq"),
                   kind, rid, number(r, "attempt"),
                   r.get("resource_id", r.get("resource")), r.get("amount", r.get("value")),
                   r.get("unit") or None, r.get("cause") or None, json.dumps(state) if state else None,
                   "lifecycle" if lifecycle else "graph" if graph else "engine", phase)


def locate(path):
    path = Path(path).resolve()
    if (path/"requests.csv").is_file() or (path/"requests_0.csv").is_file():
        return path
    if (path/"reuse.json").exists():
        return (path/load(path/"reuse.json")["records"]).resolve().parent
    if (path/"000000/requests.csv").is_file() and not (path/"000001").exists():
        return path/"000000"
    raise ValueError(f"{path}: choose a single run with --requests or a completed cell containing requests.csv")


def index_run(db, side, folder, with_single=False):
    single = not (folder/"requests.csv").is_file()
    files = ["requests_0.csv" if single else "requests.csv"]
    info = load(folder/"run.json") if (folder/"run.json").exists() else {}
    if single:
        if info.get("candidates") != 1 or "result" not in info:
            raise ValueError(f"{folder}: use a single run with --requests, not a search grid")
        recorded = load(folder/"metrics.jsonl")
        if recorded["requests_sha256"] != digest(folder/files[0]):
            raise ValueError(f"{folder}: requests_0.csv differs from the recorded result")
        files += ["run.json","metrics.jsonl"]
        info.update(kind="run", trace_sha256=recorded["input_sha256"], native=recorded,
                    args={"clock": recorded["clock"]})
    domain, mask = None, None
    if (folder/"analysis.json").is_file():
        domain = load(folder/"analysis.json").get("length_domain")
        if domain:
            source = folder/"outside2048.bits"
            if digest(source) != domain["mask_sha256"]:
                raise ValueError(f"length mask does not match analysis in {folder}")
            mask = source.read_bytes()
            files += ["analysis.json", source.name]
    life = "lifecycle_sha256" in info
    try:
        suffix = ",?,?,?" if single else ",NULL,NULL,NULL" if with_single else ""
        transform = single_request if single else lambda row: request(row, mask)
        db.executemany(f"INSERT INTO requests VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?{suffix})",
                       records(folder/files[0], transform, side))
        route = next((folder/name for name in ("decisions.csv", "routes.csv")
                      if (folder/name).is_file()), None)
        snapshots = None
        if "views_sha256" in info:
            snapshots = folder/"views.jsonl"
            if route is None or digest(snapshots)!=info["views_sha256"]:
                raise ValueError(f"missing decisions or altered worker views in {folder}")
            files.append(snapshots.name)
        if route:
            files.append(route.name)
            workers = info["rows"][0]["instances"] if snapshots else None
            db.executemany("INSERT INTO decisions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           actions(side, route, snapshots, workers))
            bad = db.execute("""
                SELECT d.id FROM decisions d LEFT JOIN requests r USING(side,id,attempt)
                WHERE d.side=? AND (r.id IS NULL OR d.actual IS NOT r.instance OR
                    CASE WHEN ? THEN r.admit_ns IS NULL OR d.send_ns NOT BETWEEN r.send_ns AND r.admit_ns
                         ELSE d.send_ns IS NOT r.send_ns END)
                LIMIT 1""", (side, life)).fetchone()
            if bad:
                raise ValueError(f"decision disagrees with request {bad[0]} in {folder}")
        engine_log, graph_log = folder/"events.csv", folder/"interaction.txt.events.csv"
        life_log = folder/"lifecycle.txt.events.csv"
        for log in (engine_log, graph_log, life_log):
            if log.is_file():
                files.append(log.name)
                db.executemany("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                               events(log, side, log == graph_log, graph_log.is_file() or life, log == life_log))
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"duplicate key in {folder}: {exc}") from exc
    n = db.execute("SELECT count(*) FROM requests WHERE side=?", (side,)).fetchone()[0]
    if single and n != recorded["n"]:
        raise ValueError(f"{folder}: expected {recorded['n']} requests, read {n}")
    if not n:
        raise ValueError(f"empty result in {folder}")
    key = info.get("sha256") or info.get("trace_sha256") or info.get("trace")
    stats = info.get("rows", [info.get("native", {})])[0]
    measured = {}
    if (folder/"execution.json").is_file():
        measured = load(folder/"execution.json")
        if measured["returncode"] or measured["run_sha256"] != digest(folder/"run.json"):
            raise ValueError(f"stale or unsuccessful measurement in {folder}")
        files.append("execution.json")
    args = info.get("args", {})
    model = info.get("configs", [{}])[0].get("model")
    if model is None and args:
        model = args.get("profile") or args.get("fees") or args.get("clock")
    return dict(path=str(folder), input_digest=key, rows=n, kind=info.get("kind") or args.get("action"),
                inference_ns=stats.get("finish_ns"), flow_end_ns=stats.get("flow_end_ns"),
                scale_end_ns=stats.get("scale_end_ns"),
                model=model, router=info.get("router"), length_domain=domain,
                prefix_outcomes=prefix_outcomes(db,side) if route else None,
                view_bytes=info.get("views_bytes"), callbacks=info.get("callbacks"),
                native_s=info.get("native_s"), elapsed_s=info.get("elapsed_s"),
                wall_s=measured.get("wall_s"), cpu_s=measured.get("cpu_s"),
                peak_bytes=measured.get("peak_bytes"), sampling_ms=measured.get("interval_ms"),
                native_vm_kib=stats.get("vm_kib"), host=stats.get("host"),
                files={f: digest(folder/f) for f in files}), info


def prefix_outcomes(db,side):
    """Check presence only. A re-entry can accumulate hits over several admissions."""
    source="""
        FROM decisions d JOIN requests r USING(side,id,attempt)
        WHERE d.side=? AND r.status='complete' AND d.visible_pages>=0 AND r.hit_tokens>=0"""
    result=dict(db.execute("""
        SELECT count(*) AS observed,
               sum(d.visible_pages>0) AS visible,
               sum(r.hit_tokens>0) AS reused,
               sum(d.visible_pages>0 AND r.hit_tokens=0) AS visible_no_hit,
               sum(d.visible_pages=0 AND r.hit_tokens>0) AS unseen_hit
    """+source,(side,)).fetchone())
    if not result["observed"]:
        return None
    for name,predicate in [("visible_no_hit","d.visible_pages>0 AND r.hit_tokens=0"),
                           ("unseen_hit","d.visible_pages=0 AND r.hit_tokens>0")]:
        if result[name]:
            example=db.execute("SELECT d.id,d.attempt "+source+" AND "+predicate+
                               " ORDER BY d.id,d.attempt LIMIT 1",(side,)).fetchone()
            result[name+"_example"]=dict(example)
    return result


EVENT_ORDER = "time_ns,phase,seq,event_id,source"


def event_difference(db, before, after):
    """Compare recorded events in display order, without aligning unrelated event IDs."""
    files = [{k:v for k,v in run["files"].items() if k.endswith("events.csv")} for run in (before,after)]
    if not any(files):
        return {"status":"unrecorded"}
    if files[0].keys()!=files[1].keys():
        return {"status":"different_sources","sources":[sorted(group) for group in files]}
    if files[0]!=files[1]:
        streams = [db.execute(f"""
            SELECT event_id,time_ns,seq,kind,id,attempt,resource,amount,unit,cause,state,source,phase
            FROM events WHERE side=? ORDER BY {EVENT_ORDER}""",(side,)) for side in (0,1)]
        for pos,(a,b) in enumerate(zip_longest(*streams)):
            if a!=b:
                return dict(status="changed",equal_prefix=pos,before=dict(a) if a else None,
                            after=dict(b) if b else None)
    count=db.execute("SELECT count(*) FROM events WHERE side=0").fetchone()[0]
    return {"status":"equal" if count else "empty","equal_prefix":count}


def attempt_filter(db,side,rid,attempt):
    # A tool retry has its own tool_attempt. Only infer a missing model attempt
    # for an ID with a single recorded dispatch attempt on that side.
    keys=db.execute("SELECT attempt FROM requests WHERE side=? AND id=? LIMIT 2",(side,rid)).fetchall()
    if len(keys)==1 and keys[0][0]==attempt:
        return "(attempt IS NULL OR attempt=?)"
    return "attempt=?"


def first_action(db):
    # For simultaneous requests the native dispatch ordinal breaks ties. A V18 winner
    # log has no such ordinal, so the result explicitly reports the fallback.
    row = db.execute("""
        SELECT a.id,a.attempt,a.dispatch_id,b.dispatch_id AS after_dispatch_id,
               a.send_ns,b.send_ns AS after_send_ns,a.actual AS before_instance,b.actual AS after_instance
        FROM decisions a JOIN decisions b USING(id,attempt)
        WHERE a.side=0 AND b.side=1 AND a.actual<>b.actual
        ORDER BY a.send_ns, a.dispatch_id, a.id, a.attempt LIMIT 1""").fetchone()
    return dict(row) if row else None


def placements(db):
    row = db.execute("""
        SELECT id,attempt,before_send_ns,after_send_ns,before_instance,after_instance
        FROM impact WHERE before_instance<>after_instance
        ORDER BY before_send_ns,id,attempt LIMIT 1""").fetchone()
    return dict(row) if row else None


def impact_at_dispatch(db, at):
    """Classify by the original dispatch order and results available at the decision time."""
    args={"cut":at["dispatch_id"], "time":at["send_ns"]}
    # Before a decision, observed outputs are immutable. A request that is still
    # active can finish at a different time, even if its dispatch was identical.
    early=db.execute("""
        SELECT a.id,a.attempt FROM requests a JOIN requests b USING(id,attempt)
        WHERE a.side=0 AND b.side=1 AND (
          (a.admit_ns IS NOT b.admit_ns AND (a.admit_ns<:time OR b.admit_ns<:time)) OR
          (a.first_ns IS NOT b.first_ns AND (a.first_ns<=:time OR b.first_ns<=:time)) OR
          (a.finish_ns IS NOT b.finish_ns AND (a.finish_ns<=:time OR b.finish_ns<=:time)))
        ORDER BY a.id,a.attempt LIMIT 1""",args).fetchone()
    if early:
        raise ValueError(f"request {early[0]}/{early[1]}: previous observations differ at the intervention")
    groups={}
    for r in db.execute("""
        WITH classified AS (
          SELECT d.dispatch_id,i.effect,i.crossing,
                 CASE WHEN d.dispatch_id=:cut THEN 'action'
                      WHEN d.dispatch_id>:cut THEN 'later'
                      WHEN a.finish_ns<=:time THEN 'finished'
                      WHEN a.first_ns<=:time THEN 'decoding'
                      ELSE 'waiting_for_first' END AS phase
          FROM decisions d JOIN requests a USING(side,id,attempt)
          JOIN impact i USING(id,attempt) WHERE d.side=0)
        SELECT phase,count(*) AS attempts,count(effect) AS compared,
               count(CASE WHEN effect<>'unchanged' THEN 1 END) AS changed_latency,
               sum(crossing='recovered') AS recovered,sum(crossing='new_miss') AS new_miss,
               min(CASE WHEN effect<>'unchanged' THEN dispatch_id END) AS first_affected
        FROM classified GROUP BY phase""",args):
        group=dict(r)
        first=group.pop("first_affected")
        if first is not None:
            group["example"]=dict(db.execute(
                "SELECT id, attempt FROM decisions WHERE side=0 AND dispatch_id=?",(first,)).fetchone())
        phase=group.pop("phase")
        groups[phase]=group
    later=db.execute("""
        SELECT a.id,a.attempt,a.dispatch_id,b.dispatch_id AS after_dispatch_id,
               a.send_ns,b.send_ns AS after_send_ns,a.proposed,b.proposed AS after_proposed
        FROM decisions a JOIN decisions b USING(id,attempt)
        WHERE a.side=0 AND b.side=1 AND a.dispatch_id>:cut AND a.proposed<>b.proposed
        ORDER BY a.dispatch_id LIMIT 1""",args).fetchone()
    return dict(send_ns=at["send_ns"],by_phase=groups,
                first_changed_proposal=dict(later) if later else None)


def intervention(db, left, right):
    forced = right.get("override")
    if not forced or left.get("override") is not None:
        return None
    for field in ("sha256", "engine_sha256", "configs", "router", "schema_version"):
        if left.get(field) is None or left[field] != right.get(field):
            return {"verified": False, "reason": f"{field} differs or missing"}
    for field in ("interaction_sha256", "profile_sha256", "lifecycle_sha256"):
        if left.get(field) != right.get(field):
            return {"verified": False, "reason": f"{field} differs"}
    if left["router"].get("source") == "in-process":
        return {"verified": False, "reason": "unidentified in-process callback"}
    at = db.execute("""
        SELECT a.dispatch_id,a.actual AS original,b.actual AS forced,a.proposed,b.proposed AS proposal,a.send_ns
        FROM decisions a JOIN decisions b USING(id,attempt)
        WHERE a.side=0 AND b.side=1 AND a.id=? AND a.attempt=0 AND b.action='override'
        """, (forced["id"],)).fetchone()
    if (not at or at["forced"] != forced["instance"] or at["proposed"] != at["proposal"]
            or db.execute("SELECT count(*) FROM decisions WHERE action='override'").fetchone()[0] != 1):
        raise ValueError("override is inconsistent with saved decisions")
    # The online ABI dispatches every input ID once. A pair of equally truncated
    # logs still joins perfectly, so use the declared population as the bound.
    expected = left["input"]["requests"]
    if right["input"]["requests"] != expected or db.execute("SELECT count(*) FROM impact").fetchone()[0] != expected:
        raise ValueError("one-factor intervention requires the declared request count on both sides")
    same = at["original"] == forced["instance"]
    cnt = db.execute("""
        SELECT count(*) AS n,
        sum(a.id<0 OR a.id>=:n OR a.attempt<>0 OR
            a.dispatch_id IS NULL OR a.dispatch_id<0 OR a.dispatch_id>=:n OR
            b.dispatch_id IS NULL OR b.dispatch_id<0 OR b.dispatch_id>=:n) AS invalid,
        sum(a.dispatch_id<=:cut AND (a.dispatch_id<>b.dispatch_id OR
            a.send_ns<>b.send_ns OR a.sample_ns<>b.sample_ns OR
            a.worker_view IS NOT b.worker_view)) AS reordered,
        sum(a.dispatch_id<:cut AND (a.proposed<>b.proposed OR a.actual<>b.actual OR
            a.visible_pages IS NOT b.visible_pages OR a.unfinished IS NOT b.unfinished)) AS prefix,
        sum(:same AND a.dispatch_id>=:cut AND (a.sample_ns IS NOT b.sample_ns OR
            a.worker_view IS NOT b.worker_view OR a.visible_pages IS NOT b.visible_pages OR
            a.unfinished IS NOT b.unfinished OR a.actual<>b.actual)) AS changed_view,
        sum(a.dispatch_id>:cut AND a.proposed<>b.proposed) AS feedback,
        sum(a.dispatch_id<>b.dispatch_id) AS order_changes,
        sum(a.send_ns<>b.send_ns) AS send_changes
        FROM decisions a JOIN decisions b USING(id,attempt) WHERE a.side=0 AND b.side=1
        """, dict(n=expected, cut=at[0], same=same)).fetchone()
    if cnt["n"] != expected or cnt["invalid"] or cnt["reordered"] or cnt["prefix"]:
        raise ValueError("one-factor intervention requires complete aligned decisions and identical prefix")
    if same:
        if cnt["feedback"] or cnt["send_changes"] or cnt["order_changes"] or cnt["changed_view"]:
            raise ValueError("forcing the original worker changed later decisions or a worker snapshot")
        if db.execute("""
            SELECT 1 FROM requests a JOIN requests b USING(id,attempt)
            WHERE a.side=0 AND b.side=1 AND (a.admit_ns IS NOT b.admit_ns OR a.status<>b.status OR
                a.first_ns IS NOT b.first_ns OR a.finish_ns IS NOT b.finish_ns OR
                a.hit_tokens IS NOT b.hit_tokens OR a.preempt IS NOT b.preempt OR
                a.computed IS NOT b.computed) LIMIT 1""").fetchone():
            raise ValueError("forcing the original worker changed request times, status or work")
    return dict(verified=True, id=forced["id"], dispatch_id=at[0], original=at["original"],
                all_worker_views_checked="views_sha256" in left and "views_sha256" in right,
                replacement=at["forced"], prefix_decisions=at[0], later_proposals_changed=cnt["feedback"],
                order_changes=cnt["order_changes"], send_changes=cnt["send_changes"],
                **impact_at_dispatch(db,at))

def counts(db, column):
    return {label: count for label, count in db.execute(
        f"SELECT {column},count(*) FROM impact GROUP BY {column}") if label is not None}


def latency(db, side):
    result = {}
    for name in ("ttft", "e2e"):
        key = f"{side}_{name}_ns"
        n = db.execute(f"SELECT count({key}) FROM impact").fetchone()[0]
        result[name + "_samples"] = n
        rank = (9*n-1)//10
        result["p90_" + name + "_ns"] = db.execute(
            f"SELECT {key} FROM impact WHERE {key} IS NOT NULL ORDER BY {key} LIMIT 1 OFFSET ?",
            (rank,)).fetchone()[0] if n else None
    return result


def compare(before, after, out, *, ttft_ms=None, e2e_ms=None, note=None):
    """Build an on-disk impact table. Thresholds apply to each completed request."""
    started = time.perf_counter()
    if ttft_ms is None and e2e_ms is None:
        raise ValueError("specify ttft_ms or e2e_ms for per-request classification")
    if note is not None and not isinstance(note, str):
        raise ValueError("comparison note must be text")
    bounds = {k: integer_ns(str(v), 6) if v is not None else None
              for k, v in (("ttft", ttft_ms), ("e2e", e2e_ms))}
    folders = [locate(before), locate(after)]
    out = Path(out).resolve()
    out.mkdir(parents=True)
    index = out / "evidence.sqlite"
    with closing(sqlite3.connect(index)) as db:
        db.row_factory = sqlite3.Row
        db.executescript("PRAGMA temp_store=FILE; PRAGMA cache_size=-16384;" + SCHEMA)
        with_single = any(not (f/"requests.csv").is_file() for f in folders)
        if with_single:
            for name in ("generated","cancel_ns","observed_first_ns"):
                db.execute(f"ALTER TABLE requests ADD COLUMN {name} INTEGER")
        (a, left), (b, right) = [index_run(db, s, f, with_single) for s, f in enumerate(folders)]
        if a["input_digest"] and b["input_digest"] and a["input_digest"] != b["input_digest"]:
            raise ValueError("different input digests; use a common trace and ID mapping")
        db.execute(PAIR, bounds)
        db.executescript("""
            CREATE UNIQUE INDEX request_pair ON impact(id,attempt);
            CREATE INDEX impact_filter ON impact(crossing,id,attempt);
            CREATE INDEX event_request ON events(side,id,time_ns,phase,seq,event_id);
            CREATE INDEX event_time ON events(side,time_ns,phase,seq,event_id);
        """)
        with (out/"impact.csv").open("w", newline="") as f:
            writer = csv.writer(f)
            rows = db.execute("SELECT * FROM impact ORDER BY id,attempt")
            writer.writerow([d[0] for d in rows.description])
            writer.writerows(rows)
        result = dict(schema_version="1.0", runs=[a,b], thresholds_ns=bounds, note=note,
                      before=latency(db, "before"), after=latency(db, "after"),
                      before_status=counts(db, "before_status"), after_status=counts(db, "after_status"),
                      presence=counts(db, "presence"), crossing=counts(db, "crossing"),
                      effect=counts(db, "effect"), first_dispatch_change=first_action(db),
                      event_comparison=event_difference(db,a,b),
                      first_placement_change=placements(db),
                      paired_decisions=db.execute("""
                          SELECT count(*) FROM decisions a JOIN decisions b USING(id,attempt)
                          WHERE a.side=0 AND b.side=1""").fetchone()[0],
                      intervention=intervention(db, left, right),
                      matched_input=bool(a["input_digest"] and b["input_digest"]))
        for side in ("before", "after"):
            result[side]["misses"] = db.execute(
                f"SELECT count(*) FROM impact WHERE {side}_met=0").fetchone()[0]
    result.update(elapsed_s=time.perf_counter()-started, index_bytes=index.stat().st_size,
                  impact_bytes=(out/"impact.csv").stat().st_size)
    save(out/"comparison.json", result)
    return result


def request_detail(db, request_id, attempt=0):
    """Fetch only the requested pair and its recorded timeline."""
    key = request_id, attempt
    pair = db.execute("SELECT * FROM impact WHERE id=? AND attempt=?", key).fetchone()
    if not pair:
        raise ValueError(f"unknown request/attempt {request_id}/{attempt}")
    detail = {"impact": dict(pair)}
    for table in ("requests", "decisions"):
        detail[table] = [dict(r) for side in (0, 1) for r in db.execute(
            f"SELECT * FROM {table} WHERE side=? AND id=? AND attempt=?", (side, *key))]
    for r in detail["decisions"]:
        r["sample_age_ns"]=r["send_ns"]-r["sample_ns"]
        admitted=next(x["admit_ns"] for x in detail["requests"] if x["side"]==r["side"])
        if admitted is not None:
            r["admission_wait_ns"]=admitted-r["send_ns"]
        view = r.pop("worker_view", None)
        if view is not None:
            r["prompt"],r["workers"] = json.loads(view)
    detail["events"] = []
    detail["more_events"] = []
    for side in (0,1):
        clause=attempt_filter(db,side,*key)
        rows = db.execute(f"""
            SELECT * FROM events WHERE side=? AND id=? AND {clause}
            ORDER BY {EVENT_ORDER} LIMIT 201""", (side, *key)).fetchall()
        detail["more_events"].append(len(rows) > 200)
        detail["events"].extend(dict(r) for r in rows[:200])
    return detail


def cli(argv):
    p = argparse.ArgumentParser(prog="servefold compare", description=__doc__)
    p.add_argument("before", type=Path)
    p.add_argument("after", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--ttft-ms")
    p.add_argument("--e2e-ms")
    p.add_argument("--note", help="experiment design note to show in Explorer")
    try:
        print(json.dumps(compare(**vars(p.parse_args(argv)))))
    except (ValueError, OSError, InvalidOperation, sqlite3.Error) as exc:
        p.error(str(exc))
