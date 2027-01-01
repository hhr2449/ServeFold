"""Render canonical observations, keeping request IDs typed and latencies in integer ns."""
from html import escape
import json

from .diff import compare


def time_label(ns):
    if ns is None:
        return "time not recorded"
    ms, fraction = divmod(abs(ns), 1_000_000)
    number = f"{ms}.{fraction:06d}".rstrip("0").rstrip(".")
    return ("−" if ns < 0 else "") + number + " ms"


def _participants(event):
    if "id" in event:
        return [event["id"]]
    values = [event[k] for k in ("left", "right") if event[k] is not None]
    field = event["field"]
    if field in ("grants", "queue_keys"):
        ids = (v[0] for v in values)
    elif field == "withdrawals":
        ids = (v["id"] for v in values)
    elif field == "victims":
        left, right = values
        i = next((i for i, pair in enumerate(zip(left, right)) if pair[0] != pair[1]),
                 min(len(left), len(right)))
        ids = (v[i] for v in values if i < len(v))
    else:
        return []
    return list(dict.fromkeys(ids))


def comparison(a, b, case):
    delta = compare(a, b, case=case, require_identity=True)
    first_request = None
    for change in delta["changed"]:
        ids = _participants(change)
        if ids:
            first_request = dict(change, request_ids=ids)
            break
    first = delta["first"]
    if first:
        first = dict(first, request_ids=_participants(first))
    return dict(status=delta["status"], first=first, first_request_change=first_request,
                missing=delta["missing"], problems=delta["problems"], coverage=delta["coverage"])


def _metrics(row):
    release = row["arrival_ns"]
    return dict(release_ns=release, admit_ns=row["admit_ns"], first_ns=row["first_ns"],
                finish_ns=row["finish_ns"], ttft_ns=row["first_ns"] - release,
                e2e_ns=row["finish_ns"] - release, preemptions=row["preemptions"],
                computed_tokens=row["computed_tokens"], cumulative_hit_tokens=row["cumulative_hit_tokens"])


def impact(case, a, b, limits):
    old, new = ({r["id"]: r for r in result["rows"]} for result in (a, b))
    rows = []
    counts = {k: dict(before=0, after=0, new=0, recovered=0) for k in limits}
    missed = 0
    for request in case["requests"]:
        key = request["id"]
        left, right = old[key], new[key]
        before, after = _metrics(left), _metrics(right)
        changes = [k for k in left if left[k] != right[k]]
        slo = {}
        for k, budget in limits.items():
            x, y = before[k + "_ns"] > budget, after[k + "_ns"] > budget
            slo[k] = ("still missed" if x else "new miss") if y else ("recovered" if x else "met")
            c = counts[k]
            c["before"] += x
            c["after"] += y
            c["new"] += y and not x
            c["recovered"] += x and not y
        missed += "new miss" in slo.values()
        rows.append({"id": key, "from": before, "to": after, "changed_fields": changes, "slo": slo})
    return dict(requests=rows, changed_requests=sum(bool(r["changed_fields"]) for r in rows),
                new_misses=missed, misses_by_limit=counts)


def _literal(obj):
    return json.dumps(obj, ensure_ascii=False)


def _describe(event):
    field = event["field"]
    parts = [time_label(event["at_ns"])]
    if "step" in event:
        parts.append(f"step {event['step']}")
    if event["request_ids"]:
        parts.append("request " + ", ".join(_literal(k) for k in event["request_ids"]))

    def value(side):
        v = event[side]
        if event.get("absent") == side:
            return "absent"
        if field == "grants":
            return f"{_literal(v[0])} granted {v[1]} position{'s' if v[1] != 1 else ''}"
        if field.endswith("_ns"):
            return time_label(v)
        if field == "admission_hits":
            return f"{v[1]} cached positions at {time_label(v[0])}"
        return _literal(v)

    names = {"grants": "Ordered grant", "victims": "Preemption", "withdrawals": "Withdrawn grant",
             "admission_hits": "Admission", "token_ns": "Token delivery", "arrival_ns": "Release",
             "first_ns": "First token", "finish_ns": "Completion", "admit_ns": "First admission"}
    label = names.get(field, field.replace("_", " ").capitalize())
    if field in ("output_ids", "token_ns", "admission_hits", "grants"):
        label += f" #{event['index'] + 1}"
    return " · ".join(parts), label, value("left"), value("right")


def describe_event(event):
    when, label, old, new = _describe(event)
    return f"{when} · {label} · {old} → {new}"


def _event(event):
    if not event:
        return "<p>No observed event difference.</p>"
    when, label, old, new = map(escape, _describe(event))
    return (f'<p class="when">{when}</p><p><b>{label}</b> &nbsp; '
            f'{old} <span class="arrow">→</span> {new}</p>')


def _delta(delta):
    out = _event(delta["first"])
    if delta["first_request_change"] and delta["first_request_change"] != delta["first"]:
        out += "<h3>First request-level change</h3>" + _event(delta["first_request_change"])
    if delta["missing"] or delta["problems"]:
        out += "<p>Incomplete evidence · " + escape(" · ".join(delta["problems"] + delta["missing"])) + "</p>"
    return out


def _side(label, item):
    verify = item["verification"]
    status = verify["status"]
    href = f'<a href="{item["receipt"]}">Fast receipt</a>'
    for k, title in (("receipt", "Reference receipt"), ("log", "Reference log")):
        if k in verify:
            href += f' · <a href="{verify[k]}">{title}</a>'
    detail = ""
    if "error" in verify:
        detail = f'<p class="error">{escape(verify["error"])}</p>'
    elif "comparison" in verify and status != "verified":
        detail = "<h3>Reference → Fast</h3>" + _delta(verify["comparison"])
    target = item["target"]
    kind = "Simulation PR" if verify["backend"] == "native" else "CPU wheel"
    identity = verify.get("loaded")
    source = f'<p>Loaded <code>{escape(identity)}</code></p>' if identity else ""
    rule = "multiple requests only" if item["single_prefill_exempt"] else "all requests"
    cap = item["effective_config"]["long_prefill_token_threshold"]
    limit = f"Cap {cap} for {rule}" if cap else "No prefill cap"
    return f"""<section><small>{label} · {kind}</small><h2>{escape(target)}</h2>
<p>Local prefill interval <b>{item["local_prefill_interval"]}</b> · {limit}</p>
<p>Reference <b>{escape(status.replace("_", " "))}</b></p>{source}{detail}<p>{href}</p></section>"""


def _rules(a, b):
    notes = []
    if a["local_prefill_interval"] != b["local_prefill_interval"]:
        notes.append("During decoding, the larger local interval can hold a new prefill until the next "
                     "eligible execution step. Capacity pressure or a cache hit leaving one position "
                     "can let it through earlier.")
    if (a["effective_config"]["long_prefill_token_threshold"]
            and a["single_prefill_exempt"] != b["single_prefill_exempt"]):
        notes.append("With only one request running or waiting, the exempt scheduler can use the full "
                     "token budget. The other scheduler still applies the configured cap.")
    return "".join(f"<p>{note}</p>" for note in notes)


def _row(row):
    before, after = row["from"], row["to"]

    def times(k):
        x, y = before[k + "_ns"], after[k + "_ns"]
        if x == y:
            return time_label(x)
        return time_label(x) + " → " + time_label(y)

    slo = " · ".join(k.upper() + " " + v for k, v in row["slo"].items()) or "—"
    cls = "miss" if "new miss" in row["slo"].values() else ""
    fields = ", ".join(row["changed_fields"]) or "unchanged"
    return (f'<tr class="{cls}"><th scope="row"><code>{escape(_literal(row["id"]))}</code></th>'
            + "".join(f"<td>{times(k)}</td>" for k in ("release", "admit", "first", "finish", "ttft", "e2e"))
            + f"<td>{slo}</td><td>{escape(fields)}</td></tr>")


_STYLE = """
:root{font:16px/1.5 system-ui,sans-serif;color:#182e3b;background:#f2f5f6}
body{max-width:1190px;margin:0 auto;padding:3vw}section{padding:1.15rem 1.45rem;background:white;
border:1px solid #dae4e6;border-radius:12px;margin:1rem 0;overflow-wrap:anywhere}
h1,h2,h3,p{margin:.4em 0}h1{font-size:clamp(1.7rem,4vw,2.5rem);letter-spacing:-.04em}
small{color:#336674;text-transform:uppercase;letter-spacing:.07em;font-weight:bold}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:1rem}.pair section{margin:0}
.when,b,a,.arrow{color:#006057}.when{font-size:1.15rem;font-weight:600}
.arrow{padding:0 .35rem}.error,.miss b{color:#923517}.miss{background:#fff2e0}
.scroll{overflow-x:auto}table{border-collapse:collapse;font-variant-numeric:tabular-nums;
width:100%;font-size:.88rem}td,th{text-align:left;padding:.65rem;border-bottom:1px solid #dae4e6}
td{white-space:nowrap}td:last-child{min-width:11rem;white-space:normal}thead{background:#eaf2f2}
code{overflow-wrap:anywhere}details{margin:1rem 0}summary{cursor:pointer}
@media(max-width:700px){.pair{grid-template-columns:1fr}section{padding:1rem}}
@media print{body{background:white;padding:0}.scroll{overflow:visible}table{font-size:8pt}td{white-space:normal}}
"""


def render(report):
    a, b = (report["targets"][k] for k in ("from", "to"))
    impact_data = report["impact"]
    rows = sorted(impact_data["requests"], key=lambda r: ("new miss" not in r["slo"].values(),
                                                         not r["changed_fields"]))
    limits = []
    for k, budget in report["limits_ns"].items():
        counts = impact_data["misses_by_limit"][k]
        limits.append(f"{k.upper()} ≤ {time_label(budget)} · misses {counts['before']} → {counts['after']}"
                      f" · {counts['new']} new · {counts['recovered']} recovered")
    slo = "<br>".join(limits) or "No latency limit supplied."
    delta = report["comparison"]
    reference = report.get("reference_comparison")
    extra = ("<section><small>Reference → reference</small><h2>" + reference["status"].capitalize() +
             "</h2>" + _delta(reference) + "</section>") if reference else ""
    name = escape(_literal(report["case_name"])) if report["case_name"] is not None else "Scripted workload"
    heading = (f'Requests with new misses · {impact_data["new_misses"]}' if limits else 'Per-request latency')
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>ServeFold upgrade report</title>
<style>{_STYLE}</style><body><main><small>ServeFold · Upgrade audit</small>
<h1>{a["target"]} → {b["target"]}</h1><p>{name} · Requests {len(rows)} · Changed rows {impact_data["changed_requests"]}</p>
<section><small>First observed change · Fast → Fast</small><h2>{delta["status"].capitalize()}</h2>
{_delta(delta)}{_rules(a,b)}</section>
<div class="pair">{_side("From",a)}{_side("To",b)}</div>{extra}
<section><small>Request impact · Fast predictions</small><h2>{heading}</h2>
<p>{slo}</p><p>Release, admission, first token and completion are simulation times.
TTFT and end-to-end latency (E2E) start at each request’s own release. Changed values read from left to right.</p>
<div class="scroll"><table><thead><tr><th>Request</th><th>Release</th><th>Admission</th><th>First token</th>
<th>Completion</th><th>TTFT</th><th>E2E</th><th>Limit</th><th>Changed fields</th></tr></thead>
<tbody>{"".join(map(_row,rows))}</tbody></table></div></section>
<section><small>Evidence</small><p>Fast engine <code>{escape(a["engine"])}</code> · Shared input SHA-256 <code>{report["case_sha256"]}</code></p>
<p>CPU wheel checks use the release control path with scripted execution. PR checks use the simulated worker.</p>
<details><summary>Effective configuration and clock</summary><p>{escape(_literal(a["effective_config"]))}</p>
<p>{escape(_literal(report["clock"]))}</p></details><p><a href="case.json">Input script</a> · <a href="report.json">JSON report</a></p>
</section></main></body></html>"""
