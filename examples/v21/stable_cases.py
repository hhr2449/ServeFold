"""Generate studies only. This does not run the engine.

Requires the C28 stable-input and external-limit extensions on PYTHONPATH.
Supply any valid user CSV for the plain study. Retry and cuts use the
anchor/probe prefix. The cases profile changes the injected seed environment.
"""
import argparse
import csv
import json
from pathlib import Path
from servefold21 import BINARY, Study
from stable_input import InputIds


def derive(root, filename, lines):
    with (root / filename).open("x", encoding="ascii", newline="\n") as out:
        for line in lines:
            print(line, file=out)
    return filename


def replace_once(lines, changes):
    if any(lines.count(k) != 1 for k in changes):
        raise ValueError("unexpected mixed seed version")
    return [changes.get(line, line) for line in lines]


def cases(source, dest, profile):
    seed = BINARY.parents[1] / "examples" / "v21" / "studies" / "mix"
    s = Study.from_csv(source, dest, mix=seed, offset_ns=1_000_000,
                       external_limit_ns=300, stable_input=True, ceiling=4097,
                       width=4, accept=2, label_base=1 << 60)
    ids = InputIds(dest)
    rules = (dest / "rules.flow").read_text(encoding="ascii").splitlines()
    s.configure(audit=True)
    if profile == "basic":
        arms = {"local": {}}
    elif profile in ("retry", "cuts"):
        # Pin to the current request only. The intervention must not depend on
        # output length, private replies or the number of later arrivals.
        key = ids.key("probe")
        logical = ids.logical(key)
        with (dest / "observed.csv").open(encoding="utf-8", newline="") as f:
            probe = next(row for row in csv.DictReader(f) if row["source_id"] == "probe")
        at = int(probe["arrival_ns"])
        if logical != 9 or at != 1_001_000 or int(probe["prompt"]) != 17:
            raise ValueError("expected the anchor/probe prefix")
        if profile == "cuts":
            arms = {name: dict(cancel=[ids.cancel(key, at + delta)])
                    for name, delta in (("in_step", 284), ("at_retire", 285))}
        else:
            # Keep the private attempt-0 script intact. Inject a P-only recovery.
            steps = (dest / "retire.steps").read_text(encoding="ascii").splitlines()
            plan = f"plan {logical} 1 1 1 1000000 714 10001"
            s.configure(rules=derive(dest, "retry.flow", rules + [f"retry {logical} 200 1 3"]),
                        steps=derive(dest, "retry.steps", steps + [plan]))
            arms = {mode: ids.override(key, 1, attempt=1, branch=mode)
                    for mode in ("fork", "replay")}
    elif profile == "cases":
        seed_rules = replace_once(rules, {"slo 1 3 105 375": "slo 1 3 105 2500",
                                         "slo 7 7 700 700": "slo 7 7 2500 2500"})
        arms = {}

        def variant(label, replacements, condition, **options):
            lines = replace_once(seed_rules, replacements)
            # Request 6 directly depends on 2. It is not a rollout member.
            lines.append(f"when 6 {condition}")
            arms[label] = dict(rules=derive(dest, label+".flow", lines), **options)

        retry = "tool 1 0 3 5 1"
        miss = {retry: "tool 1 0 3 4 1"}
        variant("success", {}, "success")
        variant("fallback", miss, "success")
        variant("barrier", {**miss, "waves mixed-async 800 7": "waves mixed-barrier 800 7"},
                "success")
        variant("exhausted", {retry: "tool 1 0 3 2 1", "tool 2 0 3 10 0": "tool 2 0 3 5 0"},
                "tool_timeout")
        variant("cancelled", {}, "cancelled", cancel=[ids.cancel(2, 250)])
    else:
        raise ValueError(f"unknown profile {profile}")
    note = dict(profile=profile, injected=list(arms), unit="ns", external_limit_ns=300,
                order="canonical arrival_ns, UTF-8 source_id", policy="builtin least",
                retry="attempt 1 forced P stop" if profile == "retry" else None,
                seed_limits=[105,2500,2500,2500] if profile == "cases" else None)
    with (dest/"injection.json").open("x", encoding="utf-8") as f:
        json.dump(note, f, indent=2)
    s.spec["provenance"]["injection"] = "injection.json"
    s.matrix(scenario=arms)
    s.save(dest/"study-stable.json")
    return dest/"study-stable.json"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--profile", choices=("basic", "retry", "cuts", "cases"), default="basic")
    args = parser.parse_args()
    print(cases(args.csv, args.out, args.profile))
