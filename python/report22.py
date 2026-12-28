"""Verify a ServeFold research index and write a self-contained, offline report."""
import argparse
from html import escape
import json
from fractions import Fraction
from pathlib import Path
from api18 import load
from study20 import signature
from workload import digest


def verify(run):
    index=load(run/"index22.json")
    if signature({k:v for k,v in index.items() if k!="id"})!=index["id"]:
        raise ValueError("research index changed")
    lock=load(run/"research.lock.json")
    if any(index[k]!=v for k,v in lock.items()) or not {"schema","version","source","config_sha256"}<=lock.keys():
        raise ValueError("run identity differs from lock")
    for rel,expected in index["artifacts"].items():
        path=(run/rel).resolve()
        if not path.is_relative_to(run) or digest(path)!=expected:
            raise ValueError("changed or misplaced evidence file "+rel)
    return index


def display(x):
    if x is None:return "—"
    if isinstance(x,(dict,list)):x=json.dumps(x,ensure_ascii=False)
    return escape(str(x))


def table(headers,rows):
    parts=['<div><table><thead><tr>']
    parts.extend('<th>'+escape(k)+'</th>' for k in headers)
    parts.append('</tr></thead><tbody>')
    for row in rows:
        parts.append('<tr>'+''.join('<td>'+display(x)+'</td>' for x in row)+'</tr>')
    parts.append('</tbody></table></div>')
    return ''.join(parts)


def detail(value):
    return '<pre>'+escape(json.dumps(value,ensure_ascii=False,indent=2))+'</pre>'


def joint(cell):
    if cell is None:return None
    return f"{cell['ok']} / {cell['n']}"


def describe(kind,r,band=None):
    if r["status"]!="complete":
        return '<h2>Partial study</h2><p>Resume the uncompleted cells before choosing a policy.</p>'
    if kind=="scale":
        m=r["metrics"]
        text='<h2>Archived service decisions</h2>'+table(
            ["Requests","Primary successes","Meets target","GPU hours","Cost"],
            [[m["requests"],m["slo_good"],m["feasible"],m["gpu_hours"],m["cost"]]])
        if r["domain"]:
            text+='<p>Requests outside the length domain of the measured profile affect confidence in all service estimates.</p>'+detail(r["domain"])
        return text+table(["Review limits","Joint successes","Meets target","Violations"],
            ([x["slo"],x["slo_good"],x["feasible"],x["violations"]] for x in r["reviews"]))
    if kind=="transfer":
        text='<h2>Service requirements and request populations</h2>'
        if band:
            text+=('<p>TTFT ≤ '+display(band["ttft_ms"])+' ms and E2E ≤ '+display(band["e2e_ms"])+' ms. '
                   'Required rate '+display(band["required_percent"])+'% per window. '
                   'Total requests across windows '+display(sum(w["requests"] for w in r["windows"]))+
                   ', counted once per window across all candidates.</p>')
        text+=('<p>Joint counts only requests meeting both limits. Separate requires enough TTFT successes '
               'and enough E2E successes, which can be different people. Each window needs the rate times '
               'its population rounded up. Transfer evaluates all three frozen choices using joint counts.</p>'
               '<p>Eligible cost is GPU nanoseconds multiplied by the hourly rate and divided by 3,600,000,000,000. '
               'Only candidates meeting the joint requirement qualify for the cost ranking. '
               'The separate diagnostic changes the gate. The all-window cost ranking requires passing every '
               'window and minimizes summed cost, then worst p90 E2E. Forced actions never compete.</p>')
        text+=table(["Window","Candidate","Total","Required","TTFT met","E2E met","Joint met",
                     "Separate eligible","Joint eligible","Cost (exact)"],
            ([w["window"],c["candidate"],c["requests"],c["needed"],c["ttft_good"],c["e2e_good"],
              c["good"],c["separate"],c["feasible"],str(Fraction(r["price"])*c["gpu_ns"]/3600000000000)]
             for w in r["windows"] for c in w["rows"]))
        if r.get("targets"):
            text+='<h3>Bound interventions</h3>'+table(
                ["Scope","Window","Replicas","Policy","Local ID","External ID","Source row","Arrival (ns)"],
                ([t[k] for k in ("scope","window","replicas","case","id","external_id","source_row","source_arrival_ns")]
                 for t in r["targets"]))
        elif "targets" not in r and any(w["impact"] for w in r["windows"]):
            text+='<p>Legacy study. Local request IDs restart in each window. Each recorded action is independent.</p>'
        text+='<h2>Frozen deployment choices</h2>'
        text+=table(["Rule","Selected","All tied"],([k,d["selected"],d["ties"]] for k,d in r["development"].items()))
        text+='<h3>Joint service in later windows</h3><p>Prices use a single GPU-hour rate of '+display(r["price"])+'. Excess cost is relative to the cheapest qualifying choice in that window.</p>'
        text+=table(["Start row","Rule","Candidate","Status","Joint successes","GPU ns","Excess cost"],
            ([w["start"],k,d["candidate"],d["state"],d["good"],d["gpu_ns"],d["extra_cost"]]
             for w in r["windows"][1:] for k,d in w["transfer"].items()))
        text+='<h3>After all windows</h3>'
        text+=table(["Lowest total cost","Lowest worst p90 E2E","Pairwise reversals"],
                    [[r["all_windows_cost"]["selected"],r["all_windows_latency"]["selected"],len(r["reversals"])]])
        if r.get("reviews"):
            text+='<h3>Threshold and price sensitivity</h3><p>These scenarios use the recorded requests. They do not change the frozen choice. Costs are capped per window. Lost and recovered refer to a single forced assignment.</p>'
            text+=table(["Scenario","Window","Cheapest eligible","Old choice eligible","Lost","Recovered","All windows"],
                ([x["rule"]["name"],w["window"],w["choice"]["best"],w["original_eligible"],
                  len(w["impact"]["lost"]) if w["impact"] else None,
                  len(w["impact"]["recovered"]) if w["impact"] else None,x["all_windows"]["best"]]
                 for x in r["reviews"] for w in x["windows"]))
        for w in r["windows"]:
            if w["impact"]:
                text+='<details><summary>Intervention at window '+display(w["window"])+'</summary>'+detail(w["impact"])+'</details>'
        return text
    if kind=="holdout":
        text=f'<h2>Paired device outcomes</h2><p>TTFT ≤ {r["ttft_ns"]:,} ns · E2E ≤ {r["e2e_ns"]:,} ns. '
        text+=f'{r["changes"]} predicted choices change when both limits must hold for the same 90% of requests.</p>'
        text+='<p>Counts use observed joint success at the predicted choice. A dash denotes no eligible choice.</p>'
        text+=table(["Suite","Task","Separate p90","Observed","Joint 90%","Observed","Best observed joint","Unsafe joint","Missed feasible"],
               ([g["suite"],g["task"],g["p90"],joint(g["marginal_observed"]),g["joint"],joint(g["joint_observed"]),
                 g["best_joint"],g["joint_unsafe"],g["joint_miss"]] for g in r["groups"]))
        return text+'<p>This evaluation uses existing measurements. Thresholds selected after observation are sensitivity studies.</p>'
    if kind=="placement":
        if r["schema"]=="cluster22/stages":
            return ('<h2>Two-stage deployment</h2><p>'+display(r["source"])+'</p>'
                    '<p>Each policy is ranked by joint misses, then drain time. A deployment needs 90% '
                    'of requests within both 900 ms TTFT and 1400 ms E2E. Times are predictions in ns.</p>'+
                    table(["Case","Requests","Peak in flight","TP2 misses","TP2 drain","PP2 misses",
                           "PP2 drain","First ranked","Deploy"],
                          ([k,len(a["records"]),a["max_inflight"],*a["choice"]["cost"]["TP2"],
                            *a["choice"]["cost"]["PP2"],a["choice"]["rank"],a["choice"]["deploy"]]
                           for k,a in r["arms"].items())))
        if r["schema"]=="cluster22/migrate":
            return ('<h2>KV migration and cancellation</h2><p>'+display(r["source"])+'</p>'
                    '<p>All times are in ns. Negative timestamps indicate an event that did not occur.</p>'+
                    table(["Plan","Attempts","Cancelled","Shared slices","Reuses","Drain"],
                          ([k,len(a["records"]),sum(x["cancelled"] for x in a["records"]),
                            a["shared_slices"],a["reused"],a["drained_ns"]] for k,a in r["arms"].items()))+
                    table(["Plan","ID","Attempt","Send","Receive","Registered","ACK","Visible","Cancelled","Drain"],
                          ([k,x["id"],x["attempt"],x["send"],x["receive"],x["registered"],x["ack"],
                            x["visible"],x["cancelled"],x["drain"]] for k,a in r["arms"].items() for x in a["records"])))
        if r["schema"]=="cluster22/pool":
            return ('<h2>Shared model placement</h2>'+
                    table(["Plan","Drain (ns)","Worst p95 TTFT (ns)","Worst p95 E2E (ns)",
                           "Cost","Eligible","Excluded by"],
                        ([k,a["stats"]["drain_ns"],a["first95"],a["end95"],a["cost"],a["eligible"],a["excluded"]]
                         for k,a in r["arms"].items()))+
                    '<h3>Decision</h3>'+detail({k:r[k] for k in ("decision","selected","best")}))
        if r["schema"]=="cluster22/live":
            return ('<h2>Online placement</h2>'+table(["Policy","Forced","Drain (ns)","Cost","Eligible"],
                ([k,a["intervention"],a["stats"]["drain_ns"],a["cost"],a["eligible"]] for k,a in r["arms"].items()))
                +'<h3>Decision</h3>'+detail({k:r[k] for k in ("decision","selected","best")}))
        return '<h2>Placement</h2>'+table(["Name","Drain (ns)","Cost (nano)"],
            ([a["name"],a["drained_ns"],a["cost_nano"]] for a in r["arms"]))+'<h3>Selected</h3>'+detail(r["selected"])+(detail(r["decisions"]) if "decisions" in r else "")
    text='<h2>'+display(r['decision'])+'</h2>'
    text+=table(["Selected","Ties","Objective","Budget"],[[r["selected"],r["ties"],r.get("objective"),r["budget"]]])
    if "reasons" in r:text+=detail(r["reasons"])
    if kind=="online":
        cols=["name","gpus","gpu_ns","cost","joint","requests","p90_e2e_ns","excluded_by"]
        return text+table(cols,([c[k] for k in cols] for c in r["candidates"]))+'<h3>Intervention</h3>'+detail(r["intervention"])
    impact=r["impact"]
    text+='<h3>Controlled intervention</h3><p>The forced action is excluded from selection. '
    text+=f'{r["matched_files"]} files matched full replay.</p>'
    text+=table(["Action","Affected request IDs","Joint success before / after","Drain before / after (ns)"],
                [[impact["point"],impact["affected"],impact["joint_ok"],impact["drained_ns"]]])
    text+='<h3>First differing record in each table</h3>'
    return text+table(["Table","Row","Event (ns)"],([v[k] for k in ("table","row","event_ns")] for v in impact["first_per_table"]))


STYLE="""body{margin:3rem auto;padding:0 1rem;max-width:70rem;color:#19293e;font:16px/1.55 system-ui}
h1,h2{line-height:1.25} h2{color:#006554}div{overflow:auto}table{border-collapse:collapse;width:100%;font-size:.91rem;font-variant-numeric:tabular-nums}
td,th{padding:.55rem .8rem;text-align:left;vertical-align:top;border-bottom:1px solid #cad5db}
th{background:#152c44;color:white}tr:nth-child(2n){background:#eff6f7}
pre,code{overflow-wrap:anywhere;white-space:pre-wrap}summary{cursor:pointer}details{margin:1.5rem 0}
@media print{div{overflow:visible}table{font-size:9pt}tr{break-inside:avoid}}"""


def report(run, out):
    index=verify(Path(run).resolve())
    result=index["result"]
    band=result.get("slo")
    if index["kind"]=="transfer" and result["status"]=="complete" and band is None:
        # Early exports kept the limits in the verified per-grid manifest.
        manifest=next(p for p in index["artifacts"] if p.startswith("w0/m") and p.endswith("/manifest.json"))
        slo=load(Path(run)/manifest)["config"]["common"]["slo"]
        band=dict(slo,required_percent=int(Fraction(str(slo["min_rate"]))*100))
    count=len(index["artifacts"])
    title="ServeFold · "+display(index["kind"])+" · "+display(index["version"])
    html=('<!doctype html><html lang="en"><meta charset="utf-8">'
          '<meta name="viewport" content="width=device-width,initial-scale=1">'
          '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
          '<title>'+title+'</title><style>'+STYLE+'</style><body><h1>'+title+'</h1>'
          '<p>Research ID <code>'+display(index["id"])+'</code></p>'
          +describe(index["kind"],result,band)+
          '<details><summary>Research index and '+str(count)+' verified file digests</summary>'
          +detail(index)+'</details></body></html>')
    with Path(out).open("x",encoding="utf-8") as f:
        f.write(html)
    return dict(id=index["id"],verified=count,report=str(out),sha256=digest(Path(out)))


def cli(argv):
    p=argparse.ArgumentParser(prog="servefold report",description=__doc__)
    p.add_argument("--run",required=True,type=Path)
    p.add_argument("--out",required=True,type=Path)
    try:
        print(json.dumps(report(**vars(p.parse_args(argv)))))
    except (ValueError,OSError,KeyError) as error:
        p.error(str(error))
