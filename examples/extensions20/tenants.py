"""Measure a state-dependent prefill limit for two synthetic tenants."""
import argparse
import csv
import json
from pathlib import Path
import subprocess


def rows(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--prefix", type=Path, help="offline installation prefix")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir()
    if args.prefix:
        include = args.prefix / "libexec/servefold/src"
        sf = args.prefix / "bin/servefold"
    else:
        root = Path(__file__).resolve().parents[2]
        include, sf = root / "src", root / "servefold"

    for policy in ("fixed", "adaptive"):
        subprocess.run(["cc", "-std=c11", "-O2", "-fPIC", "-shared", "-I", include,
                        "-DFIXED_CAP=" + str(int(policy == "fixed")), Path(__file__).with_suffix(".c"),
                        "-o", out / (policy + ".so")], check=True)

    with (out / "tenants.csv").open("x", newline="") as results:
        writer = csv.writer(results)
        writer.writerow(["bulk_prompt", "policy", "rounds", "second_bulk_tokens", "second_total_tokens",
                         "bulk_ttft_ns", "interactive_ttft_ns", "last_finish_ns"])
        for prompt in (104, 105):
            trace = out / f"pair-{prompt}.csv"
            trace.write_text(f"arrival_ns,input_length,output_length\n0,{prompt},1\n0,64,1\n")
            for policy in ("builtin", "fixed", "adaptive"):
                run = out / f"p{prompt}-{policy}"
                config = dict(kind="policy", trace=trace.name, apc="off", admission="grant",
                              pool=dict(batch=2, budget=64, pages=16, chunk=32))
                if policy != "builtin":
                    config["extensions"] = dict(scheduler=policy+".so")
                spec = run.with_suffix(".json")
                spec.write_text(json.dumps(config, indent=2) + "\n")
                subprocess.run([sf, "extend", "--config", spec, "--out", run, "--events"], check=True)
                requests = {int(r["id"]): r for r in rows(run/"requests.csv")}
                rounds = []
                for event in rows(run/"events.csv"):
                    if event["kind"] == "round":
                        rounds.append({})
                    elif event["kind"] == "grant":
                        rounds[-1][int(event["id"])] = int(event["amount"])
                writer.writerow([prompt, policy, len(rounds), rounds[1][0], sum(rounds[1].values()),
                                 requests[0]["first"], requests[1]["first"],
                                 max(int(r["finish"]) for r in requests.values())])
    print((out/"tenants.csv").read_text(), end="")


if __name__ == "__main__":
    main()
