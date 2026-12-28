"""Compare measured ngram policies across completed studies using the installed SDK."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

RULES = ("scalar", "prefix", "fixed", "adaptive")


def example(dest):
    sys.path.insert(0, str(Path(sys.prefix)/"libexec/servefold/examples/v21"))
    from spec_inputs22 import prepare
    path = prepare(dest)
    spec = json.loads(path.read_bytes())
    steps = dest/spec["common"].pop("steps")
    spec["runs"] = {}
    for rule in RULES:
        file = dest/(rule+".steps")
        file.write_text(steps.read_text().replace(" prefix hold ", f" {rule} hold "))
        spec["runs"][rule] = dict(steps=file.name)
    spec["rates"] = {k: spec["rates"]["live"] for k in RULES}
    path.write_text(json.dumps(spec, indent=2))
    return path


def canonical(data, rule):
    lines = [row.split() for row in data.decode("ascii").splitlines() if row.strip()]
    plans = set()
    programs = set()
    for row in lines:
        if row[0] == "plan":
            plans.add(tuple(row[1:3]))
        if row[0] == "ngram":
            if row[4] != rule:
                raise ValueError(f"{rule}: policy does not match its declared name")
            programs.add(tuple(row[1:3]))
            row[4] = "_"
    if not plans or programs != plans:
        raise ValueError("require ngram on every planned attempt")
    return lines


def window(root):
    from servefold import intervene
    root = Path(root)
    rows = {}
    key = None
    for rule in RULES[1:]:
        report = intervene(["decoder", root, "scalar", rule])
        if report.get("reason") == "different_work":
            raise ValueError(f"{rule}: changed prompts, workflow or committed output")
        identity = {k:report[k] for k in ("study_sha256","snapshot_sha256","package_id","binary_sha256")}
        if key is None:
            key = identity
        elif key != identity or rows["scalar"] != report["arms"]["scalar"]:
            raise ValueError("different reference or snapshot between pairs")
        rows.update(report["arms"])
    if rows["scalar"]["work"]["drafted"]:
        raise ValueError("scalar reference proposed drafts")
    raw = (root/"study.json").read_bytes()
    if sha256(raw).hexdigest() != key["study_sha256"]:
        raise ValueError("study changed")
    spec = json.loads(raw)
    for rule in RULES:
        path = root/rows[rule]["steps"]
        data = path.read_bytes()
        if path.stem != sha256(data).hexdigest():
            raise ValueError("step file changed")
        program = canonical(data, rule)
        if rule == "scalar":
            reference = program
        elif program != reference:
            raise ValueError(f"{rule}: only the ngram policy may change")
    return dict(**key, budget=report["budget"], rate=spec["runs"]["scalar"]["draft_ns"],
                rates=spec["rates"]["scalar"], arms=rows)


def select(windows):
    if len({w["study_sha256"] for w in windows}) != len(windows):
        raise ValueError("duplicate study")
    if len({(w["package_id"],w["binary_sha256"]) for w in windows}) != 1:
        raise ValueError("need the same installed simulator")
    excluded = {r:{w["study_sha256"]:w["arms"][r]["excluded"] for w in windows
                   if w["arms"][r]["excluded"]} for r in RULES}
    out = dict(status="refused", selected=None, excluded=excluded, scores={},
               order=["max_excess_nano","total_nano","total_drained_ns"],
               studies=[w["study_sha256"] for w in windows])
    common = [r for r in RULES if not excluded[r]]
    if not common:
        out.update(reason="no_common_eligible_rule")
        return out
    floor = [min(row["bill"]["cost_nano"] for row in w["arms"].values()
                 if not row["excluded"]) for w in windows]
    for r in common:
        rows = [w["arms"][r] for w in windows]
        costs = [row["bill"]["cost_nano"] for row in rows]
        out["scores"][r] = [max(x-y for x,y in zip(costs,floor)),sum(costs),
                            sum(row["work"]["drained_ns"] for row in rows)]
    best = min(out["scores"].values())
    winners = [r for r in common if out["scores"][r] == best]
    if len(winners) == 1:
        out.update(status="selected", selected=winners[0])
    else:
        out.update(reason="tie", tied=winners)
    return out


def decide(paths):
    windows = [window(path) for path in paths]
    overall = select(windows)
    groups = {}
    for w in windows:
        groups.setdefault(w["rate"], []).append(w)
    return dict(overall=overall, by_draft_ns={k:select(v) for k,v in groups.items()}, windows=windows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--example", type=Path)
    parser.add_argument("results", nargs="*", type=Path)
    args = parser.parse_args()
    if args.example and not args.results:
        print(example(args.example))
    elif args.results and not args.example:
        print(json.dumps(decide(args.results), indent=2))
    else:
        parser.error("use --example DIR or supply completed result directories")
