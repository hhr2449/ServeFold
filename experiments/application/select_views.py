"""Offline identification of tuning gains and boundary cases. No additional simulations."""
import argparse
import csv
import hashlib
import json
from fractions import Fraction
from pathlib import Path
from bench import load, metrics, save, table
from grids import AXES, GRID, MASTER, GROUPS, PRIMARY, DELTA, VIEWS, key

OUTCOMES = ("n", "done", "p90_ttft_ns", "p90_e2e_ns", "finish_ns", "drain_ns", "initial_hits",
            "hit", "preempt", "redo_tokens", "computed", "admissions", "delivered", "steps")
FIELDS = ("ordinal", *AXES, *OUTCOMES)


def feasible(r, thresholds):
    return (r["status"] in ("complete", "reused") and r["done"] == r["n"]
            and all(r[k] <= v for k, v in thresholds.items()))


def full(path, expected, digest):
    data = metrics(path)
    ids = {r["ordinal"]: r for r in data}
    missing = {c["ordinal"] for c in expected} - set(ids)
    if missing or len(data) != len(expected) or len(ids) != len(expected):
        raise ValueError(f"unknown or duplicate cells in {path}, missing {sorted(missing)}")
    for c in expected:
        r = ids[c["ordinal"]]
        if (key(c) != key(r) or r["status"] not in ("complete", "reused") or
                r["input_sha256"] != digest or r["n"] != 10000 or r["done"] != r["n"]):
            raise ValueError(f"unresolved or incompatible {path} cell {c}")
    return ids


def same(row, ref):
    fields = [k for k in (*AXES, *OUTCOMES) if row[k] != ref[k]]
    if fields:
        raise ValueError(f"cell {row['ordinal']} disagrees on {fields}")


def report(r):
    return {k: r[k] for k in FIELDS}


def select(rows, configs, bounds):
    choices = [rows[c["ordinal"]] for c in configs if feasible(rows[c["ordinal"]], bounds)]
    return len(choices), min(choices, key=lambda r: (r["pages"], r["ordinal"]), default=None)


def identify(out, pilot, extended):
    target = load(out / "target.json")
    bounds, digest = target["limits_ns"], target["input_sha256"]
    primary = full(out/"primary", PRIMARY, digest)
    views = dict(VIEWS)
    all_rows = primary.copy()
    expected = load(pilot/"expected_ids.json")
    if {g: [c["ordinal"] for c in v] for g, v in views.items()} != expected:
        raise ValueError("frozen views changed")
    result = out / ("extended" if extended else "analysis")
    result.mkdir()
    if extended:
        all_rows.update(full(out/"delta", DELTA, digest))
        views["g10240"] = MASTER
    else:
        default, = metrics(out/"default")
        same(default, primary[target["ordinal"]])
        for r in full(out/"coarse", GROUPS["coarse"], digest).values():
            same(r, primary[r["ordinal"]])
        for r in metrics(out/"ask"):
            ref = primary[r["ordinal"]]
            if r["status"] in ("bound", "early_reject"):
                if feasible(ref, bounds):
                    raise ValueError(f"false rejection of {r['ordinal']}")
            else:
                same(r, ref)
    baseline = primary[target["ordinal"]]
    winners = {"default": baseline}
    view_table = []
    for name, configs in views.items():
        count, best = select(all_rows, configs, bounds)
        winners[name] = best
        view_table.append(dict(view=name, cells=len(configs), feasible=count,
            infeasible=len(configs)-count, unknown=0, **report(best)))
    table(result / "views.csv", view_table)
    g = {k: v["pages"] for k,v in winners.items()}
    save(result / "contrasts.json", dict(
        capacity_only=g["default"]-g["g8"], default_to_four=g["g8"]-g["g32"],
        four_to_all=g["g32"]-g["g1280"], additional_tuning=g["g8"]-g["g1280"],
        finer_capacity_at_four=g["g12"]-g["g32"], finer_capacity_at_all=g["g480"]-g["g1280"],
        schedule_at_coarse=g["g12"]-g["g480"], schedule_at_full=g["g32"]-g["g1280"],
        interaction=(g["g32"]-g["g1280"])-(g["g12"]-g["g480"])))
    for d in [load(out/"pick.stdout"), load(out/"ask/decision.json")]:
        if d["decision"] != "optimal" or d["best"]["ordinal"] != winners["g1280"]["ordinal"]:
            raise ValueError("ask / pick disagree")
    save(result / "frozen.json", dict(target=target, winners={k: report(v) for k,v in winners.items()}))
    used = {r["ordinal"] for r in winners.values()}
    roles = {}
    index = {key(r): r for r in all_rows.values()}
    for name, r in winners.items():
        roles[name] = r["ordinal"]
        if name == "default":
            continue
        smaller = [c["pages"] for c in views[name] if c["pages"] < r["pages"]]
        if smaller:
            roles[name+"_prev"] = index[(max(smaller), *key(r)[1:])]["ordinal"]
        flip = "decode_first" if r["policy"] == "fcfs" else "fcfs"
        roles[name+"_toggle"] = index[(*key(r)[:-1], flip)]["ordinal"]
        if name in ("g1280", "g10240"):
            near = [v for v in all_rows.values() if v["pages"] == r["pages"] and not feasible(v,bounds)]
            if near:
                closest = min(near, key=lambda v: (max(Fraction(v[k],lim) for k,lim in bounds.items()),
                                                  v["ordinal"]))
                roles[name+"_closest_fail"] = closest["ordinal"]
            roles[name+"_default_settings"] = index[(r["pages"], *key(baseline)[1:])]["ordinal"]
    table(result/"boundaries.csv", [dict(role=k, feasible=int(feasible(all_rows[i],bounds)),
                                         **report(all_rows[i])) for k,i in roles.items()])
    verify = set(roles.values())
    if extended:
        prior = out / "analysis"
        used -= {r["ordinal"] for r in load(prior/"transfer.json")}
        verify -= {r["ordinal"] for r in load(prior/"validate.json")}
        # Preserve provenance of each run's elapsed time in the source tables.
        # Combined rows are for lookup only.
        manifests = [load(out/part/"manifest.json") for part in ("primary","delta")]
        sources = [hashlib.sha256(json.dumps(m, sort_keys=True).encode()).hexdigest() for m in manifests]
        for manifest in manifests:
            del manifest["candidates"]
        if manifests[0] != manifests[1]:
            raise ValueError("incompatible experiments for extended lookup")
        merged = dict(manifests[0], sources=sources, candidates=MASTER)
        save(result/"manifest.json", merged)
        identity = hashlib.sha256(json.dumps(merged, sort_keys=True).encode()).hexdigest()
        with (out/"primary/surface.csv").open() as f:
            fields = next(csv.reader(f))
        if "experiment_id" not in fields:
            fields.append("experiment_id")
        records = []
        for i in sorted(all_rows):
            row = {k: all_rows[i].get(k, "") for k in fields}
            row.update(candidates=len(MASTER), elapsed_s="", experiment_id=identity)
            records.append(row)
        table(result/"surface.csv", records)
    save(result/"validate.json", [MASTER[i] for i in sorted(verify)])
    save(result/"transfer.json", [MASTER[i] for i in sorted(used)])
    print((result/"views.csv").read_text())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--pilot", type=Path, required=True)
    p.add_argument("--extended", action="store_true")
    identify(**vars(p.parse_args()))
