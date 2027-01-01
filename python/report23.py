"""Offline routing study report. Render only evidence from this run."""
from html import escape
import json


def label(decision):
    if not decision["ties"]:
        return "No feasible candidate"
    selected = escape(decision["selected"])
    if len(decision["ties"]) > 1:
        return selected + " (tied by cost with " + ", ".join(map(escape,decision["ties"][1:])) + ")"
    return selected


def render(result,path,plan):
    from diagnose23 import matches
    pairs = [(a["name"],b["name"]) for a in plan["candidates"] for b in plan["candidates"] if matches(a,b)]
    s = result["slo"]
    clock = ("synthetic position clock" if result["clock"] == "position" else
             "TP1 4090 price model · simulated decisions, synthetic link")
    parts = ["""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ServeFold · Routing study</title>
<style>
body{font:16px/1.5 system-ui,sans-serif;color:#173341;max-width:1050px;margin:3em auto;padding:0 1.4em}
h1,h2{line-height:1.18}h1{font-size:2.2em}h2{margin-top:1.7em}
article{padding:.6em 1em;background:#eaf5f3;border-left:4px solid #0a7166}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
td,th{text-align:right;padding:.55em;border-bottom:1px solid #bdcbd4;white-space:nowrap}
th:first-child,td:first-child{text-align:left}a{color:#0c627b}
div{overflow:auto}pre,code{overflow-wrap:anywhere;white-space:pre-wrap}
.ok{color:#08735c}.fail{color:#a33820}small{color:#506879}
</style><main>""",f"""<small>{result['version']} · J1 · {clock}</small>
<h1>Which routing policy meets the target?</h1>
<article>Development choice <strong>{label(result['development'])}</strong><br>
Best in hindsight across all windows <strong>{label(result['hindsight'])}</strong></article>
<p>The same {s['required_percent']}% of all arrivals must receive their first token within
{s['ttft_ns']:,} ns and finish within {s['e2e_ns']:,} ns. Both limits include equality.
All arrivals count. A capacity failure excludes the deployment even when the percentage is met. Separate counts may refer to different people.</p>
<p>Each window starts cold. Among qualifying deployments, minimize replica count × time to drain.
Break cost ties by input order. The hindsight choice must pass every window and minimizes
total replica time. The single intervention does not enter either ranking.</p>"""]
    for w in result["windows"]:
        i = w["window"]
        parts.append(f"<h2>Window {i} · {'Development' if not i else 'Holdout'}</h2>")
        if i:
            a = w["locked"]
            parts.append(f"<p>Locked policy outcome <b>{a['state']}</b>. Best here {label(w['best'])}.</p>")
        parts.append(f"""Arrival speed ×{w['speed']} · <a href="w{i}/input/ids.csv">Original identities</a> ·
<a href="w{i}/input/trace.csv">Normalized arrivals</a>
<div><table><thead><tr><th>Policy</th><th>Replicas</th><th>TTFT</th><th>End</th>
<th>Joint</th><th>Needed</th><th>Incomplete</th><th>Transfers</th><th>GPU·ns</th><th>Evidence</th>
</tr></thead><tbody>""")
        for c in w["cells"]:
            name = escape(c["candidate"])
            root = f"w{i}/cells/{name}"
            parts.append(f"""<tr><td>{name}</td><td>{c['replicas']}</td><td>{c['ttft_good']}</td>
<td>{c['e2e_good']}</td><td class="{'ok' if c['feasible'] else 'fail'}"><b>{c['good']}/{c['requests']}</b></td>
<td>{c['needed']}</td><td>{c['failed']+c['cancelled']}</td><td>{c['transfers']}</td><td>{c['gpu_ns']:,}</td>
<td><a href="{root}/requests.csv">requests</a> · <a href="{root}/events.csv">events</a> ·
<a href="{root}/decisions.csv">dispatch</a> · <a href="{root}/transfers.csv">transfers</a></td></tr>""")
        parts.append("</tbody></table></div>")
        if pairs:
            t = result["intervention"]
            row = t["target"]["source_row"] if t and t["target"]["window"]==i else w["start"]
            parts.append("""<details><summary>Explain a transfer decision for a request in this window</summary>
<p>Set STUDY to this report’s directory. Use an original source row from the identities link above. 
The examples choose the intervention target when present, otherwise the first arrival. Pick a new output directory for each execution.</p>""")
            for off,on in pairs:
                parts.append(f'<pre>servefold diagnose23 "$STUDY" --window {i} --off {off} --on {on} --source-row {row} --out diagnosis-{i}-{off}-{on}</pre>')
            parts.append("</details>")
    x = result["intervention"]
    if x:
        t = x["target"]
        i = t["window"]
        r = x["outcome"]
        earlier_note = ""
        if x["first_earlier_affected"]:
            change = x["first_earlier_affected"]
            a,b = change["original"],change["alternate"]
            earlier_note = (f"<article><b>{x['earlier_dispatched_affected']} earlier dispatch(es) changed.</b> "
                            f"Request {escape(a['external_id'])} was already in flight. "
                            f"Its first-token latency changed from {a['ttft_ns']} to {b['ttft_ns']} ns. "
                            f"Joint pass changed from {a['joint']} to {b['joint']}.</article>")
        parts.append(f"""<h2>Single dispatch intervention</h2>
<p>Window {i}, {escape(t['candidate'])}, source row {t['source_row']}, request
<strong>{escape(t['external_id'])}</strong> (local ID {t['id']}) from {t['original_instance']}
to {t['instance']}. {x['changed']} requests changed, {x['rerouted']} changed replica,
{x['new_miss']} lost service and {x['recovered']} recovered. The original assignment was replayed and matched. Joint passes after replay
<b>{r['good']}/{r['requests']}</b>, {r['needed']} needed.</p>
{earlier_note}
<a href="w{i}/impact.csv">Per-request impact</a> · <a href="w{i}/alternate/events.csv">Alternative events</a> ·
<a href="w{i}/cells/{escape(t['candidate'])}/slices.csv">Original link timeline</a> ·
<a href="w{i}/alternate/slices.csv">Alternative link timeline</a>
<details><summary>First different dispatch and resource event</summary>
<pre>{escape(json.dumps([x['first_dispatch'],x['first_event']],indent=2,ensure_ascii=False))}</pre></details>""")
    parts.append(f"""<hr><a href="inputs.json">Input hashes</a> · <a href="program.json">Software</a> ·
<a href="development.json">Lock</a> · <a href="result.json">Results</a>
<p><code>{result['fingerprint']}</code></p></main></html>""")
    path.write_text("\n".join(parts),encoding="utf8")
