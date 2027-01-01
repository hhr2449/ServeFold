"""Explain a priced live24 execution using its receipt and original input."""
import argparse
from bisect import bisect_left
from collections import defaultdict
import csv
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from inspect24 import checked
from priced24 import require, resolve


def explain(config, folder):
    path, root = Path(config), Path(folder)
    receipt = checked(root)
    request = json.loads(path.read_bytes())
    require(not request.pop("compare", False), "expected a single arm")
    c, bill = resolve(request, path.parent)
    require("pricing.json" in receipt["files"] and bill == json.loads((root/"pricing.json").read_bytes()),
            "price sources or input changed")
    return reconcile(root, receipt, c, bill)


def reconcile(root, receipt, c, bill):
    """Apply one resolved quote to the exact configuration in an already checked receipt."""
    def bound(name):
        require(name in receipt["files"], "receipt lacks " + name)
        return root / name

    def rows(table):
        with bound(table + ".csv").open(encoding="utf8", newline="") as stream:
            yield from csv.DictReader(stream)

    require(c == json.loads(bound("config.json").read_bytes()), "execution differs from quoted plan")
    rates = dict(c.get("p_prices_ns", []))
    wire, each, extra = c["wire"], c["d"][0][2], c["d_first_extra_ns"]
    step = c.get("d_reservation") in ("step", "poll")
    requests_only = c.get("observability") == "requests"
    completed, cancelled, commands, ack, source = {}, {}, {}, {}, {}
    if requests_only:
        identities = list(rows("attempts"))
        for r in identities:
            key = r["dispatch_id"]
            (completed if int(r["finish_ns"]) >= 0 else cancelled)[key] = r
            source[key] = int(r["unlock_ns"])
            if int(r["received_ns"]) < 0:
                continue
            commands[key] = dict(pages=r["pd_pages"], end_ns=r["received_ns"], queued_ns=r["reserve_ns"])
            if step:
                # No publication on an in-flight cancellation. In that case
                # the priced B1 decoder's grant boundary serves as the clock.
                if int(r["ready_ns"]) >= 0:
                    ack[key] = int(r["ready_ns"])
                elif c.get("p_release") != "step":
                    ack[key] = source[key]
    else:
        identities = rows("identity")
        completed = {r["id"]: r for r in rows("requests")}
        cancelled = {r["id"]: r for r in rows("cancelled")}
        for r in rows("commands"):
            require(r["kind"] == "0" and r["id"] not in commands, "expected at most one PD per dispatch")
            commands[r["id"]] = r
        if step:
            ack = {r["id"]: int(r["ack_ns"]) for r in rows("acknowledged")}
        source = {r["id"]: int(r["unlock_ns"]) for r in rows("source")}
    charges = defaultdict(list)
    starts, ends = [], []
    for r in rows("charges"):
        charges[r["id"]].append(r)
        if requests_only and step and r["stage"] == "1":
            starts.append(int(r["start_ns"]))
            ends.append(int(r["compute_end_ns"]))
    result, seen = [], set()
    for item in identities:
        key = item["dispatch_id"]
        require(key not in seen, "duplicate dispatch")
        seen.add(key)
        p = [r for r in charges[key] if r["stage"] == "0"]
        d = [r for r in charges[key] if r["stage"] == "1"]
        require(len(p) <= 1 and len(d) <= bill["target"]["outputs"], "unexpected grant count")
        positions = int(p[0]["positions"]) if p else 0
        if requests_only:
            require(positions == int(item["p_tokens"]) and len(d) == int(item["d_rounds"]),
                    "attempt work differs from billed work")
        p_cost = (rates[positions] if rates else c["p"][0][2]) if p else 0
        if p:
            require(int(p[0]["compute_ns"]) == p_cost, "P charge differs from quote")
        for i, r in enumerate(d):
            add = 0 if i else extra
            require(int(r["outputs"]) == i and int(r["first_extra_ns"]) == add
                    and int(r["compute_ns"]) == each + add, "D grant differs from quote")
        setup = payload = pages = contention = ack_delay = release_delay = hold = 0
        if key in commands:
            w = commands[key]
            pages = int(w["pages"])
            setup, payload = wire["setup_ns"], pages * wire["ns_per_page"]
            if not requests_only:
                require(pages * wire["page_bytes"] == int(w["bytes"]), "transfer size mismatch")
            received = int(w["end_ns"])
            contention = received - int(w["queued_ns"]) - setup - payload
            hold = source[key] - received
            require(min(contention, hold) >= 0, "wire clock mismatch")
            if step and key not in ack:
                require(requests_only and key in cancelled, "missing D acknowledgement")
                # A grant starting at receipt time cannot block this receipt.
                prior = bisect_left(starts, received) - 1
                ack[key] = max(received, ends[prior]) if prior >= 0 else received
            accepted = ack.get(key, received)
            ack_delay, release_delay = accepted - received, source[key] - accepted
            require(min(ack_delay, release_delay) >= 0, "acknowledgement clock mismatch")
        first = each + extra if d else 0
        later = each * max(0, len(d)-1)
        total = p_cost + setup + payload + first + later
        row = dict(dispatch_id=int(key), id=c["requests"][int(item["id"])]["id"],
                   p_positions=positions, pd_pages=pages, paid_rounds=len(d), service_ns=total,
                   P_ns=p_cost, setup_ns=setup, payload_ns=payload, D_first_ns=first, D_later_ns=later,
                   wire_wait_ns=contention, ack_wait_ns=ack_delay, source_hold_ns=release_delay,
                   received_to_unlock_ns=hold)
        if key in completed:
            r = completed[key]
            elapsed = int(r["finish_ns"]) - int(r["arrival_ns"])
            wait = elapsed - total - contention - ack_delay
            require(wait >= 0 and len(d) == int(r["output"]) and key in commands and p,
                    "completed attempt cannot be reconciled")
            row.update(result="completed", model_ns=elapsed, other_wait_ns=wait, visible=int(r["output"]))
        else:
            r = cancelled[key]
            row.update(result="cancelled", visible=int(r["output"]),
                       drain_ns=int(r["released_ns"]) - int(r["cancel_ns"]))
        result.append(row)
    require(seen == completed.keys() | cancelled.keys() and seen >= charges.keys() | commands.keys(),
            "unattributed physical work")
    if requests_only:
        drain = next(rows("drain"))
        require(sum(r["pd_pages"] for r in result) * wire["page_bytes"] == int(drain["pd_bytes"]),
                "PD byte total differs from drain")
        for field, aggregate in (("ack_wait_ns","ack_wait_ns"),("source_hold_ns","source_wait_ns")):
            require(sum(r[field] for r in result) == int(drain[aggregate]), "drain differs on " + aggregate)
    report = dict(schema="ServeFold.ledger24/1", version=receipt["version"], source=receipt["source"],
                  scope=bill["scope"], measured_online=False, samples_digest=bill["samples_digest"],
                  service_ns=sum(r["service_ns"] for r in result), attempts=result)
    if c.get("inflight_kv") == "repeat":
        state, = rows("inflight")
        merged = int(state["merged_pages"])
        require(state["policy"] == "repeat" and 0 <= merged <= sum(x["pd_pages"] for x in result),
                "inconsistent merged-page receipt")
        report.update(merged_after_transfer=merged,
                      already_in_payload_ns=merged * wire["ns_per_page"])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config")
    parser.add_argument("folder")
    a = parser.parse_args()
    try:
        print(json.dumps(explain(a.config, a.folder), indent=2))
    except ValueError as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()
