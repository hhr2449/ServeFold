"""Two simultaneous users. Bound the decision over complete historical D records."""
import argparse
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from device24 import digest, fit
from priced24 import resolve, require


def clocks(bill, samples, saved):
    require(digest(samples) == bill["samples_digest"], "samples differ from the price source")
    a = bill["P"]["ns"]
    prep = a["tail"] + a["pack"]
    for r in samples["samples"]:
        if r["role"] != "remote" or r["tokens"] != bill["tokens"]:
            continue
        t = r["ns"]
        wire = prep + t["transfer"]
        rate = t["transfer"] // bill["native_pages"]
        first = sum(t[k] for k in ("verify", "publish", "register", "first"))
        yield dict(record=r["archive"] + "/" + r["id"], outlet=wire, reduced=wire-saved*rate,
                   first=first + t["decode"] % 3, decoder=first + t["decode"])


def boundary(config, samples, warm=None):
    path = Path(config)
    c, bill = resolve(json.loads(path.read_bytes()), path.parent)
    require(len(c["requests"]) == 2 and c.get("prefill_cache") is True and "reuse" in bill
            and c["wire"].get("policy") == "fifo" and "slo" in c and "override" not in c
            and c.get("d_reservation") in ("pages", "step"), "requires two resident users, fifo, SLO, pages or step")
    x, y = c["requests"]
    policy = c.get("inflight_kv","wait")
    require(policy in ("wait","repeat"), "unknown inflight_kv")
    require(policy != "repeat" or c.get("host_pages",0) == 0, "repeat requires host_pages=0")
    for r in (x, y):
        require(r.keys() == {"id", "p", "d", "keys"}, "requires simultaneous plain requests with page keys")
    require(x["id"] != y["id"] and x["keys"] == y["keys"] and x["keys"], "expected two IDs and the same nonempty prefix")
    hits = len(x["keys"]) * c.get("key_pages", 1)
    raw = json.loads(Path(samples).read_bytes())
    profile = json.loads((path.parent / bill["pricing"]["profile"]).read_bytes())
    require(fit(raw) == profile, "sample replay does not reproduce the component table")
    records = list(clocks(bill, raw, hits))
    require(records, "no complete remote records at this width")
    p = bill["isolated_ns"]["P"]
    predicted = dict(c["p_prices_ns"])[x["p"] - hits * bill["target"]["page"]]
    lo, hi = warm if warm is not None else (predicted, predicted)
    require(0 < lo <= hi, "invalid warm P interval")
    tf, end = c["slo"]["ttft_ns"], c["slo"]["e2e_ns"]
    # In this regime all early receipts finish by X's last token. A late
    # step reservation starts then. Keep each D record whole on each side.
    evidence = []
    max_warm = min(a["outlet"] + a["decoder"] for a in records) - max(b["reduced"] for b in records)
    for a in records:
        last = p + a["outlet"] + a["decoder"]
        require(p + a["outlet"] + a["first"] <= tf and last <= end, "X itself may fail")
        for b in records:
            require(b["outlet"] <= a["decoder"] and p + hi + b["reduced"] <= last,
                    "not all page reservations can hide transfer behind X")
            first_y, last_y = last + b["first"], last + b["decoder"]
            require(first_y <= tf and last_y <= end, "even an early Y may fail")
            require(first_y + b["reduced"] > tf or last_y + b["reduced"] > end,
                    "a late Y may still meet both limits")
            evidence.append((first_y,last_y,first_y+b["reduced"],last_y+b["reduced"]))
    # In wait mode the pending key blocks early page reservations. Under
    # repeat, a page reservation before X publishes resends the full packet.
    # At equality both policies can reserve Y after X publishes.
    qmin, qmax = min(a["outlet"] for a in records), max(a["outlet"] for a in records)
    can_miss = hi > qmin
    can_save = policy=="repeat" and lo < qmax
    winners = ([] if can_save else ["pages"]) + ([] if can_miss else ["step"])
    early = sum(hi<a["outlet"] for a in records) if policy=="repeat" else 0
    ties = sum(hi<=a["outlet"] and (policy=="wait" or lo==hi==a["outlet"]) for a in records)
    late = sum(lo>a["outlet"] for a in records)
    segments = {k:[min(v),max(v)] for k,v in zip(("early_first","early_last","late_first","late_last"),zip(*evidence))}
    return dict(schema="ServeFold.boundary24/1", scope="conditional", measured_online=False,
                samples_digest=bill["samples_digest"], price_assumption=bill["reuse"]["assumption"],
                assumed_P_ns=predicted, examined_P_ns=[lo,hi], maximum_certified_P_ns=max_warm,
                records=len(records),
                X_outlet_ns=[qmin,qmax], Y_ns=segments, shared_prefix_pages=hits,inflight_kv=policy,
                potential_repeat_pages=hits if can_save else 0,
                step_always_passes=not can_miss, pages_always_passes=True, universal_optima=winners,
                safety_first="step" if can_save and not can_miss else "pages",
                step_status="refuse" if lo > qmax else "unresolved" if can_miss else "eligible",
                need_for_step=None if not (lo <= qmax and can_miss) else "compare Y P completion with X D receipt in one window",
                at_examined_interval=dict(tied=ties,only_pages=late,step_saves=early,
                                          uncertain=len(records)-ties-late-early),
                outlet_records_ns={a["record"]:a["outlet"] for a in records})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config")
    parser.add_argument("samples")
    parser.add_argument("--warm-ns", type=int, nargs=2, metavar=("MIN", "MAX"))
    args = parser.parse_args()
    try:
        print(json.dumps(boundary(args.config, args.samples, args.warm_ns), indent=2))
    except ValueError as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()
