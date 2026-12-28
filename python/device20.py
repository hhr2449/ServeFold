"""Verify a local device archive against its frozen predictions and report decisions."""
import argparse
from collections import defaultdict
import csv
from datetime import datetime
from decimal import InvalidOperation
from fractions import Fraction
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
import tarfile

from api18 import ROOT, load, save
from workload import digest, integer_ns


def p90(values):
    return sorted(values)[(9*len(values)-1)//10] if values else None


def latency(records, lengths):
    ttft, e2e, tpot = [], [], []
    if records.keys() != lengths.keys():
        raise ValueError("measured and predicted request ID sets differ")
    for i, (send, _, first, finish, *_) in records.items():
        if not send <= first <= finish:
            raise ValueError(f"request {i}: invalid device times")
        ttft.append(first-send)
        e2e.append(finish-send)
        if lengths[i] > 1:
            tpot.append(Fraction(finish-first, lengths[i]-1))
    return {"ttft90":p90(ttft), "e2e90":p90(e2e), "tpot90":float(p90(tpot)) if tpot else None}


def verify_values(measured, table, case):
    for key, value in measured.items():
        if table[key] != value:
            raise ValueError(f"{case} {key}: reported {table[key]}, reconstructed {value}")


def error(actual, predicted):
    if not actual or predicted is None:
        return None
    return 100*(predicted-actual)/actual


def domain(archive, sealed, role):
    engines = []
    start = None
    with tarfile.open(archive) as src:
        for item in src:
            name = Path(item.name).name
            if name == "start.utc":
                start = src.extractfile(item).read().decode("ascii").strip()
            if name.endswith(".json") and (name == "meta.json" or name.startswith("meta-")):
                meta = json.load(src.extractfile(item))
                config = meta["cfg"]
                fields = ("dtype", "tensor_parallel_size", "block_size", "max_num_seqs",
                          "max_num_batched_tokens", "enable_prefix_caching", "async_scheduling",
                          "scheduler_reserve_full_isl", "enforce_eager", "max_model_len")
                engines.append(dict(model=Path(config["model"]).name, vllm=meta["vllm"],
                                    torch=meta["torch"], **{k:config[k] for k in fields}))
    if len(engines) != (2 if role=="dual" else 1) or engines[0] != engines[-1]:
        raise ValueError("missing or inconsistent device configurations")
    def utc(t):
        return datetime.fromisoformat(t.replace("Z","+00:00"))
    return dict(engine=engines[0], instances=len(engines), start_utc=start,
                recorded_seal_before_start=utc(sealed["utc"]) < utc(start) if start else None,
                step_table_sha256=sealed["table"] if role=="dual" else sealed["files"]["step.bin"])


def service(records, limits):
    ttft, e2e = limits
    failures = [i for i, (send, _, first, finish, *_) in records.items()
                if first-send > ttft or finish-send > e2e]
    return dict(joint_failed=len(failures), first_failed_id=min(failures, default=None),
                joint_90_met=10*len(failures) <= len(records))


def margins(row, prefix, limits):
    return [limit-row[f"{prefix}_{key}_ns"] for limit,key in zip(limits, ("ttft","e2e"))]


def check_points(group, source, decisions):
    # Keep one witness per window and source. Retain exact thresholds for reproduction.
    points = []
    for d in decisions:
        for c in group:
            limits = d["limits_ns"]
            actual = margins(c, "actual", limits)
            predicted = margins(c, "predicted", limits)
            false_accept = min(actual)<0<=min(predicted)
            false_reject = min(predicted)<0<=min(actual)
            if false_accept:
                reason, key = "false accept", (0, min(actual))
            elif false_reject:
                reason, key = "false reject", (1, min(predicted))
            else:
                reason, key = "nearest predicted boundary", (2, abs(min(predicted)))
            points.append((key, dict(case=c["case"], source=source, reason=reason, limits_ns=limits,
                                     actual_margin_ns=actual, predicted_margin_ns=predicted)))
    return min(points, key=lambda p:p[0])[1]


def capacity_choices(cases, limits):
    ttft, e2e = limits
    def valid(prefix):
        return sorted(c["pages"] for c in cases
                      if c[prefix+"_ttft_ns"] <= ttft and c[prefix+"_e2e_ns"] <= e2e)
    measured, predicted = valid("actual"), valid("predicted")
    return dict(limits_ns=limits, actual=measured, predicted=predicted,
                false_accept=sorted(set(predicted)-set(measured)),
                false_reject=sorted(set(measured)-set(predicted)),
                extra_pages=predicted[0]-measured[0] if predicted and measured else None)


def report_single(cases, comparisons, limits_user, records, forecasts):
    groups = defaultdict(list)
    for c in cases:
        groups[c["case"].rsplit("-",1)[0]].append(c)
    declared, boundary = [], []
    for reference in comparisons["decisions"]:
        name = reference["window"]
        if name not in groups:
            raise ValueError(f"unknown decision window {name}")
        limits = [integer_ns(str(value),6) for value in reference["limits_ms"]]
        rebased = capacity_choices(groups[name], limits)
        verify_values({k:rebased[k] for k in ("actual","predicted","false_accept","false_reject","extra_pages")},
                      reference, name)
        declared.append(dict(window=name, **rebased))
    for window, group in sorted(groups.items()):
        for origin in group:
            for percent in (95,100,105):
                limits = [origin[k]*percent//100 for k in ("predicted_ttft_ns","predicted_e2e_ns")]
                boundary.append(dict(window=window, based_on=origin["case"], percent=percent,
                                     **capacity_choices(group, limits)))
    rows = {"prespecified":declared, "prediction_boundary_only":boundary}
    if limits_user is not None:
        rows["user"] = [dict(window=w, **capacity_choices(g, limits_user)) for w,g in sorted(groups.items())]
    points = []
    for name, group in sorted(groups.items()):
        for source, decisions in rows.items():
            subset = [d for d in decisions if d["window"] == name]
            if not subset:
                raise ValueError(f"{name}: no {source} decisions")
            for d in subset:
                for key, data in (("actual",records), ("predicted",forecasts)):
                    # Joint feasibility implies both marginal p90 constraints.
                    d[key+"_joint_90"] = sorted(c["pages"] for c in group
                        if c["pages"] in d[key] and service(data[c["case"]], d["limits_ns"])["joint_90_met"])
            points.append(check_points(group, source, subset))
    return rows, points


def report_dual(cases, raw):
    # The fourth arm is an explicit intervention and never competes as a free policy.
    rankings, points = [], []
    for pages in sorted({c["pages"] for c in cases}):
        eligible = [c for c in cases if c["pages"]==pages and not c["case"].endswith("-changed")]
        def winners(key):
            best = min(c[key] for c in eligible)
            return sorted(c["case"] for c in eligible if c[key]==best)
        actual = winners("actual_e2e_ns")
        free, fixed = winners("predicted_e2e_ns"), winners("fixed_e2e_ns")
        best = min(c["actual_e2e_ns"] for c in eligible)
        def regret(labels):
            return {c["case"]:c["actual_e2e_ns"]-best for c in eligible if c["case"] in labels}
        rankings.append(dict(pages=pages, observed=actual, free=free, fixed_assignment=fixed,
                             free_regret_ns=regret(free), fixed_regret_ns=regret(fixed),
                             free_disagrees=actual != free, fixed_disagrees=actual != fixed))
        for c in eligible:
            if c["route_difference_ids"]:
                points.append(dict(case=c["case"], first_route_difference_id=c["route_difference_ids"][0],
                                   observed_winner=c["case"] in actual, free_winner=c["case"] in free,
                                   fixed_winner=c["case"] in fixed))
    overrides = []
    for case in cases:
        label = case["case"]
        if label.endswith("-changed"):
            base = raw[label.replace("-changed","-least")]["owners"]
            alt = raw[label]["owners"]
            if len(base)!=len(alt):
                raise ValueError("inconsistent measured owner counts")
            overrides.append(dict(case=label, changed_ids=[i for i,(a,b) in enumerate(zip(base,alt)) if a!=b]))
    return {"ranking_p90_e2e":rankings, "measured_changes":overrides}, points


def device(archive, seal, comparison, out, *, ttft_ms=None, e2e_ms=None):
    """Import one local collection and verify case-level measurements and predictions."""
    archive, seal, comparison, out = [Path(p).resolve() for p in (archive,seal,comparison,out)]
    if (ttft_ms is None) != (e2e_ms is None):
        raise ValueError("supply both --ttft-ms and --e2e-ms")
    try:
        limits = [integer_ns(str(x),6) for x in (ttft_ms,e2e_ms)] if ttft_ms is not None else None
    except InvalidOperation as exc:
        raise ValueError("SLO limits must be decimal milliseconds") from exc
    sealed, reference = load(seal), load(comparison)
    if digest(archive)!=reference["archive"] or digest(seal)!=reference["seal"]:
        raise ValueError("measurement archive or prediction seal digest mismatch")
    plan = seal.parent/"forecast.json"
    expected = sealed["plan"] if "plan" in sealed else sealed["files"]["forecast.json"]
    if digest(plan)!=expected:
        raise ValueError("forecast differs from the prediction seal")
    forecast = load(plan)
    out.mkdir(parents=True)
    dest = out/"import"
    importer = ROOT/"experiments/device20/import20.py"
    process = subprocess.run([sys.executable,"-E","-B",str(importer),str(archive),str(dest)],
                             capture_output=True, text=True)
    if process.returncode:
        raise ValueError(process.stderr.strip() or "archive validation failed")
    meta = load(dest/"index.json")
    dual = meta["role"] == "dual"
    deployment = domain(archive, sealed, meta["role"])
    raw = reference["results"] if dual else {c["case"]:c for c in reference["results"]}
    if raw.keys() != meta["cases"].keys():
        raise ValueError("measured and comparison case sets differ")
    records = defaultdict(dict)
    lengths = defaultdict(dict)
    owners = defaultdict(dict)
    capacities = {}
    with (dest/"requests.csv").open(newline="") as f:
        for r in csv.DictReader(f):
            name, i = r["case"], int(r["id"])
            if i in records[name]:
                raise ValueError(f"{name}: duplicate request {i}")
            records[name][i] = [int(r[k]) for k in ("arrival_ns","first_step_ns","first_ns","finish_ns",
                                                     "cached","preempt","computed")]
            lengths[name][i] = int(r["output"])
            capacities[name] = int(r["pages"])
            owners[name][i] = int(r["owner"])
    cases, forecasts = [], {}
    primary = [900000000,1400000000]
    for name, info in sorted(meta["cases"].items()):
        case = raw[name]
        assigned = [owners[name][i] for i in sorted(owners[name])]
        forecast_key = name
        if dual and name.endswith("-changed"):
            forecast_key += "-" + str(owners[name][2])
        prediction = forecast[forecast_key]
        pred = {int(i):v for i,v in prediction["records"].items()}
        forecasts[name] = pred
        actual = latency(records[name],lengths[name])
        predicted = latency(pred,lengths[name])
        verify_values(actual, case["measured"], name)
        verify_values(predicted, case["free" if dual else "forecast"], name)
        verify_values(predicted, prediction["metrics"], name)
        row = dict(case=name, pages=capacities[name], requests=info["requests"], steps=info["steps"])
        for prefix, data, scores in (("actual",records[name],case["measured"]),
                                     ("predicted",pred,case["free" if dual else "forecast"])):
            failed = service(data, primary)
            verify_values({"failed":failed["joint_failed"]},scores,name)
            row[prefix+"_primary"] = failed
            if limits is not None:
                row[prefix+"_user"] = service(data, limits)
        for metric in ("ttft","e2e","tpot"):
            val, est = actual[metric+"90"], predicted[metric+"90"]
            row.update({f"actual_{metric}_ns":val, f"predicted_{metric}_ns":est,
                        f"{metric}_error_pct":error(val,est)})
        if dual:
            if records[name] != {int(i):v for i,v in case["actual_records"].items()}:
                raise ValueError(f"{name}: mismatched measured request records")
            if assigned != case["owners"]:
                raise ValueError(f"{name}: mismatched actual assignments")
            if len(prediction["owners"]) != len(assigned):
                raise ValueError(f"{name}: different predicted assignment count")
            missed = [i for i, pair in enumerate(zip(assigned, prediction["owners"])) if pair[0]!=pair[1]]
            if len(missed)!=case["mismatches"]:
                raise ValueError(f"{name}: inconsistent route differences")
            row.update(coverage="dual TP1, independent clocks", fixed_e2e_ns=case["fixed"]["e2e90"],
                       route_difference_ids=missed, completion_overlap_ns=case["completion_overlap_ns"],
                       cache_effect_ids=info["cache_effect_ids"], feedback_effect_ids=info["feedback_effect_ids"])
        else:
            if len(case["per_id"]) != len(pred) or {p["id"] for p in case["per_id"]} != pred.keys():
                raise ValueError(f"{name}: missing or repeated comparison ID")
            for pair in case["per_id"]:
                i = pair["id"]
                if records[name][i] != pair["actual"] or pred[i] != pair["predicted"]:
                    raise ValueError(f"{name}: first measurement mismatch at request {i}")
            parts = case["coverage"]
            exact = parts.get("decode_exact",0)+parts.get("prefill_exact",0)
            if sum(parts.values())!=info["steps"] and sum(parts.values())!=case["control"]["sim_steps"]:
                raise ValueError(f"{name}: coverage denominator differs from recorded steps")
            row.update(coverage=f"{exact}/{sum(parts.values())} exact shapes", shape_counts=parts,
                       control_match=case["control"]["first_diff"] is None,
                       planned_first_difference=case["first_planned_diff"])
        if limits is not None:
            for prefix in ("actual","predicted"):
                margin = margins(row, prefix, limits)
                row[prefix+"_user"].update(margin_ns=margin, both_p90_met=min(margin)>=0)
        cases.append(row)
    errors = {}
    for metric in ("ttft","e2e","tpot"):
        vals = [abs(c[metric+"_error_pct"]) for c in cases if c[metric+"_error_pct"] is not None]
        errors[metric] = {"median_abs_pct":median(vals) if vals else None, "max_abs_pct":max(vals,default=None)}
    if dual:
        decisions, points = report_dual(cases, raw)
    else:
        decisions, points = report_single(cases, reference, limits, records, forecasts)
    result = dict(schema_version="1.0", role=meta["role"], archive_sha256=meta["origin"],
                  seal_sha256=reference["seal"], sealed_utc=sealed["utc"], comparison_sha256=digest(comparison),
                  scope="Matched measurement cases only. Other workloads and GPU settings are unverified.",
                  domain=deployment, primary_limits_ns=primary, user_limits_ns=limits,
                  errors=errors, cases=cases, decisions=decisions, validation_points=points)
    save(out/"device.json", result)
    return result


def cli(argv):
    parser = argparse.ArgumentParser(prog="servefold device", description=__doc__)
    for key in ("archive", "seal", "comparison", "out"):
        parser.add_argument("--"+key, type=Path, required=True)
    parser.add_argument("--ttft-ms", help="optional user SLO with --e2e-ms")
    parser.add_argument("--e2e-ms", help="optional user SLO with --ttft-ms")
    try:
        result = device(**vars(parser.parse_args(argv)))
        print(result["role"], len(result["cases"]), "verified cases", result["errors"])
    except (KeyError, ValueError, TypeError, OSError) as exc:
        parser.error(str(exc))
