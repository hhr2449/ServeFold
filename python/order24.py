"""Resolve one hardware quote, compare four live reception controls, verify the choice."""
import argparse
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import entry24
import study24
from device24 import digest
from ledger24 import reconcile
from priced24 import require, resolve


def prepare(config):
    raw = study24.read(config)
    require("pricing" in raw and "slo" in raw, "expected pricing and joint deadlines")
    require(not raw.keys() & {"inflight_kv", "d_order", "override", "compare"},
            "leave both controls open and provide a single live workload")
    require(raw.get("observability") == "requests" and raw.get("host_pages") == 0,
            "use requests observability and host_pages=0")
    c, bill = resolve(raw, config.parent)
    # Bind the original input and exact price sources even for numerically equal clocks.
    c["source"] = "pricing24/" + digest(bill)
    arms = [dict(name=policy + "-" + order, set=dict(inflight_kv=policy, d_order=order))
            for policy in ("wait", "repeat") for order in ("ready", "reserve")]
    return dict(schema="ServeFold.batch24/1", base=c, candidates=arms), bill


def decide(root, plan, bill):
    batch = root / "batch"
    state = study24.load(batch)
    receipt, executed, summary = state
    require(executed == plan and study24.read(root / "pricing.json") == bill,
            "batch differs from this input or price archive")
    vote = study24.vote(batch, state, 100)
    rows = {}
    for arm in plan["candidates"]:
        name = arm["name"]
        record = summary["arms"][name]
        if record["status"] != "complete":
            rows[name] = dict(error=record["error"])
            continue
        folder = batch / "arms" / name
        c = plan["base"] | arm["set"]
        ledger = reconcile(folder, study24.read(folder / "receipt24.json"), c, bill)
        paid = ledger["attempts"]
        totals = {k: sum(r[k] for r in paid) for k in
                  ("P_ns", "setup_ns", "payload_ns", "D_first_ns", "D_later_ns", "pd_pages", "wire_wait_ns")}
        result = record["summary"]
        require(totals["pd_pages"] * c["wire"]["page_bytes"] == result["dma_by_kind"]["pd"],
                "PD traffic differs from the native batch")
        rows[name] = dict(passed=result["passed"], service_ns=ledger["service_ns"],
                          merged_pages=ledger.get("merged_after_transfer", 0), **totals)
    feasible = [r["name"] for r in vote["live"] if r["eligible"]]
    choice = None
    if vote["status"] == "selected":
        choice = min(feasible, key=lambda name: rows[name]["pd_pages"])
    return dict(schema="ServeFold.order24/1", source=receipt["source"], version=receipt["version"],
                receipt_sha256=vote["receipt_sha256"], scope=bill["scope"], measured_online=False,
                pricing_sha256=digest(bill), reuse=bill.get("reuse", {}).get("assumption"),
                rule="all pass, then fewest PD pages, then input order", logical=vote["logical"],
                status=vote["status"], choice=choice, study24_choice=vote["choice"], arms=rows), vote


def run(config, folder, *, verify=False):
    root = Path(folder)
    plan, bill = prepare(Path(config))
    if not verify:
        root.mkdir(parents=True)
        study24.save(root / "pricing.json", bill)
        entry24.batch(plan, root / "batch", implementation="fast")
    decision, vote = decide(root, plan, bill)
    for name, value in (("selection.json", vote), ("order.json", decision)):
        if verify:
            require(study24.read(root / name) == value, name + " differs from verified results")
        else:
            study24.save(root / name, value)
    return decision


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("config")
    p.add_argument("folder")
    p.add_argument("--verify", action="store_true", help="check an existing result without executing the engine")
    a = p.parse_args()
    try:
        print(json.dumps(run(a.config, a.folder, verify=a.verify), indent=2))
    except (ValueError, OSError, RuntimeError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
