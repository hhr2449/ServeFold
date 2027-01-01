"""Trace one frozen decision through a four-cell transfer diagnostic."""
import argparse
import csv
from html import escape
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from api18 import load
from experiment23 import program, verify23
from explain23 import CELLS, run
from outcome23 import rows, scored, first_difference
from study20 import atomic_json
from workload import digest


def matches(a,b):
    """Only the link settings may differ. Do not coerce clocks, routes or unsupported features."""
    def base(c):
        return {k:v for k,v in c.items() if k not in ("name","transfer")}
    return (a.get("transfer",{}).get("ns_per_page",0)==0 and
            b.get("transfer",{}).get("ns_per_page",0)>0 and
            b["model"]=="position" and set(base(b)) <= {"model","route","pool","cache"} and
            base(a)==base(b))


def locate(ids, request, source_row):
    if request is None and source_row is None:
        raise ValueError("specify the original --request or --source-row in the chosen window")
    for item in rows(ids):
        if ((request is None or item["external_id"]==request) and
                (source_row is None or int(item["source_row"])==source_row)):
            return item
    raise ValueError("no such original request in this window. Check input/ids.csv")


def detail(cell,ids,slo,target):
    """Follow a direct copy or a cached remote page back to the transfer that supplied it."""
    i = target["id"]
    person = next(x for x in scored(cell,ids,slo) if x["id"]==int(i))
    events = [x for x in rows(cell/"events.csv") if x["id"]==i]
    owners = {x["cause"] for x in events if x["kind"]=="remote_hit"}
    owners.add(i)
    transfers = [x for x in rows(cell/"transfers.csv") if x["id"] in owners]
    streams = {x["transfer_id"] for x in transfers}
    slices = [x for x in rows(cell/"slices.csv") if x["transfer_id"] in streams]
    assignment = next(x for x in rows(cell/"decisions.csv") if x["id"]==i)
    return dict(outcome=person,dispatch=assignment,events=events,transfers=transfers,slices=slices)


def index_people(root,ids):
    with (root/"indexed.csv").open("x",encoding="utf-8",newline="") as f:
        for i,(a,b) in enumerate(zip(rows(ids),rows(root/"people.csv"),strict=True)):
            if a["id"]!=b["id"] or i!=int(a["id"]):
                raise ValueError("diagnostic request order changed")
            del b["request_id"]
            if i==0:
                writer = csv.DictWriter(f, list(a)+list(b)[1:])
                writer.writeheader()
            writer.writerow({**a,**b})


def diagnose(study,out,*,window,off,on,request=None,source_row=None):
    """Validate a complete study, reconcile both natural paths and inspect a single original request."""
    study,out = Path(study).resolve(),Path(out).resolve()
    if out.exists():
        raise FileExistsError(f"choose a new diagnostic directory: {out}")
    receipt = verify23(study)
    plan = load(study/"inputs.json")["plan"]
    if load(study/"program.json")!=program(plan):
        raise ValueError("diagnosis requires the recorded software and Python")
    if type(window) is not int or not 0<=window<len(plan["windows"]):
        raise ValueError("window is outside the frozen study")
    candidates = {c["name"]:c for c in plan["candidates"]}
    if off not in candidates or on not in candidates or not matches(candidates[off],candidates[on]):
        raise ValueError("choose matching position-clock candidates with link off and on, no extra modes")
    winner = load(study/"result.json")
    w = winner["windows"][window]
    endpoints = {c["candidate"]:c for c in w["cells"] if c["candidate"] in (off,on)}
    src = study/f"w{window}"
    ids = src/"input/ids.csv"
    target = locate(ids,request,source_row)
    trace = src/"input/window.kvt"
    slo = plan["slo"]
    cfg = {k:v for k,v in candidates[on].items() if k!="name"}
    cfg.update(slo=slo,trace="window.kvt")
    out.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as tmp:
        import shutil
        tmp = Path(tmp)
        shutil.copyfile(trace,tmp/"window.kvt")
        atomic_json(tmp/"diagnostic.json",cfg)
        root = tmp/"four"
        x = run(tmp/"diagnostic.json",root)
        checks = {}
        for cell,label in (("off",off),("on",on)):
            original = src/"cells"/label
            hashes = {p.name:digest(p) for p in original.glob("*.csv")}
            observed = {p.name:digest(p) for p in (root/cell).glob("*.csv")}
            if hashes!=observed or x["cells"][cell]["metrics"]["good"]!=endpoints[label]["good"]:
                raise ValueError(f"natural endpoint {label} differs from the frozen execution")
            checks[label] = hashes
        index_people(root,ids)
        report = dict(schema="ServeFold.diagnose23/1",study=receipt,window=window,
                      development=winner["development"],window_best=w["best"],locked=w.get("locked"),
                      off=off,on=on,endpoints=endpoints,matched=checks,source=target,
                      source_ids_sha256=digest(ids),indexed_sha256=digest(root/"indexed.csv"),
                      first_resource_difference=first_difference(root/"off/events.csv",root/"on/events.csv"),
                      explanation_sha256=digest(root/"explanation.json"),deployment_candidates=[],
                      cells={name:detail(root/name,ids,slo,target) for name in CELLS})
        if x["status"]=="complete":
            from queue_delta23 import explain
            report["queues"] = explain(root,report)
        render(root,report,x)
        report["report_sha256"] = digest(root/"report.html")
        atomic_json(root/"diagnosis.json",report)
        root.rename(out)
    return report


def render(root,r,x):
    t,s = r["source"],x["slo"]
    def name(v):
        return escape(v) if v else "no feasible candidate"
    parts = [f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ServeFold · window {r['window']} · {escape(t['external_id'])}</title>
<style>body{{max-width:66rem;margin:3rem auto;padding:0 1rem;font:16px/1.55 system-ui;color:#173341}}
a{{color:#08685e}}section,div{{overflow:auto}}table{{border-collapse:collapse;width:100%;white-space:nowrap}}
th,td{{padding:.55rem;text-align:right;border-bottom:1px solid #b8cdd1;font-variant-numeric:tabular-nums}}
th:first-child,td:first-child{{text-align:left}}article{{background:#e8f6f1;padding:1rem}}
details{{margin:1rem 0}}pre{{overflow-wrap:anywhere;white-space:pre-wrap}}</style><main>
<small>Window {r['window']} · position clock · retrospective analysis</small>
<h1>Request {escape(t['external_id'])}</h1>
<p>Source row {t['source_row']}, arrival {t['source_arrival_ns']} ns, local ID {t['id']}.
Development chose <b>{name(r['development']['selected'])}</b>.
Window choice <b>{name(r['window_best']['selected'])}</b>.
Locked result <b>{r['locked']['state'] if r['locked'] else 'development'}</b>.</p>
<article>Both limits apply to the same request. First token ≤ {s['ttft_ns']:,} ns and finish ≤ {s['e2e_ns']:,} ns from arrival.
At least {x['required']} of {x['requests']} requests must meet both.
A capacity failure excludes a policy. B and C replay recorded assignments and cannot be deployed.</article>
<p>A and D reproduce all recorded CSV tables for {name(r['off'])} and {name(r['on'])}. B enables transfers with A’s assignments.
C disables transfers with D’s assignments. Counts include every arrival.</p>
<div><table><thead><tr><th>Cell · link / routes</th><th>Replica</th><th>First ns</th><th>End ns</th><th>Joint</th><th>Remote tokens</th><th>Window passes</th></tr></thead><tbody>"""]
    labels = ("A · off / A","B · on / A","C · off / D","D · on / D")
    for label,k in zip(labels,CELLS):
        y = r["cells"][k]["outcome"]
        parts.append(f"""<tr><td><a href="#{k}">{label}</a></td><td>{y['instance']}</td><td>{y['ttft_ns']}</td>
<td>{y['e2e_ns']}</td><td>{'pass' if y['joint'] else 'miss'}</td><td>{y['remote_tokens']}</td>
<td>{x['cells'][k]['metrics']['good']}</td></tr>""")
    parts.append("</tbody></table></div>")
    if x["effects"]:
        e = x["effects"]["good"]
        parts.append(f"""<p>Net change in passes {e['total']:+}. A→B→D gives {e['direct_old']:+} and {e['feedback_on']:+}.
A→C→D gives {e['feedback_off']:+} and {e['direct_new']:+}. Interaction {e['interaction']:+} is already included.</p>""")
    else:
        parts.append("<p>At least one cell is incomplete. The decomposition is withheld.</p>")
    parts.append("""<a href="indexed.csv">All original identities and four outcomes</a> ·
<a href="diagnosis.json">Request trace and receipts</a> · <a href="explanation.json">Window totals</a>
<h2>Request history and serving transfers</h2><p>Transfers include the request’s own streams and the suppliers of its remote hits.
Slices show paid service and the number of competing streams.</p>""")
    for label,k in zip(labels,CELLS):
        d = r["cells"][k]
        parts.append(f"""<section id="{k}"><h3>{label}</h3><a href="{k}/events.csv">All events</a> ·
<a href="{k}/transfers.csv">All streams</a> · <a href="{k}/slices.csv">All slices</a>""")
        if not d["transfers"]:
            parts.append("<p>No transfer for this request or its remote hits.</p>")
        for item in d["transfers"]:
            peak = max((int(a["contenders"]) for a in d["slices"] if a["transfer_id"]==item["transfer_id"]),default=0)
            parts.append(f"""<p>Stream {item['transfer_id']} · replica {item['source']} → {item['target']},
{item['start_ns']}–{item['end_ns']} ns, {item['paid_bytes']} bytes paid, peak {peak} active.</p>""")
        parts.append(f"<details><summary>Show dispatch, events and slices</summary><pre>{escape(json.dumps(d,indent=2,ensure_ascii=False))}</pre></details></section>")
    if "queues" in r:
        parts.append("<h2>Who was still in the queue?</h2><p>Counts are per replica in ID order. A predecessor can affect this dispatch without sending KV to the selected request.</p>")
        q = r["queues"]
        first = q["first_reroute_through_target"]
        witnesses = [q["target"]]
        if first and first["request"]["id"]!=q["target"]["request"]["id"]:
            witnesses.insert(0,first)
        for witness in witnesses:
            person=witness["request"]
            parts.append(f"<h3>{escape(person['external_id'])} · source row {person['source_row']}</h3>")
            for key in ("off","on"):
                snap=witness[key]
                counts=[len(a["unfinished"]) for a in snap["workers"]]
                parts.append(f"<p>Link {key} · {snap['send_ns']} ns · counts {counts} · replica {snap['chosen']}</p>")
            for p in witness["changed_predecessors"]:
                before,after=p["off"],p["on"]
                stream=after["direct_transfer"]
                paid=f" · {stream['paid_bytes']} bytes transferred" if stream else ""
                parts.append(f"<p>Predecessor {escape(p['external_id'])} (source row {p['source_row']}) · finish {before['finish_ns']} → {after['finish_ns']} ns{paid}</p>")
    parts.append("</main></html>")
    (root/"report.html").write_text("\n".join(parts),encoding="utf-8")


def cli(argv):
    p = argparse.ArgumentParser(prog="servefold diagnose23",description=__doc__,allow_abbrev=False)
    p.add_argument("study",type=Path)
    p.add_argument("--window",type=int,required=True)
    p.add_argument("--off",required=True)
    p.add_argument("--on",required=True)
    p.add_argument("--request",help="original external ID")
    p.add_argument("--source-row",type=int,help="zero-based physical source row before normalization")
    p.add_argument("--out",type=Path,required=True)
    a = p.parse_args(argv)
    r = diagnose(**vars(a))
    print(json.dumps(dict(window=r["window"],source=r["source"],matched=list(r["matched"]),
                          report=str(a.out/"report.html"),deployment_candidates=[]),ensure_ascii=False))
