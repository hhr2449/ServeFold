"""Resolve device24 components into live24 clocks, before dispatch or admission."""
from hashlib import sha256
import json
from pathlib import Path

from device24 import STACK, digest, inspect_profile, quote


def require(ok, why):
    if not ok:
        raise ValueError("pricing: " + why)


def read(base, path):
    require(isinstance(path, str) and path and not Path(path).anchor, "expected a relative JSON path")
    raw = (base / path).read_bytes()
    return json.loads(raw), sha256(raw).hexdigest()


def prefill_prices(profile, t, prompt, jobs, basis, cold, key_pages):
    """Cover every possible prefix length, without predicting a future hit."""
    require(basis in ("cold_at_remaining", "proportional", "flat"), "unknown reuse assumption")
    require(all(isinstance(j.get("keys", []), list) for j in jobs), "expected an array of page keys")
    require(type(key_pages) is int and key_pages >= 1, "expected positive key_pages")
    shared = max(len(j.get("keys", [])) for j in jobs) * key_pages
    low = prompt - shared * t["page"]
    prices = []
    for positions in range(low, prompt + 1, t["page"]):
        kv = positions - t["suffix"]
        ref = quote(profile, t, dict(role="P", tokens=kv))
        require(ref["status"] == "priced", f"possible P grant outside calibrated widths ({positions})")
        ns = dict(cold_at_remaining=ref["ns"]["prefill"], flat=cold,
                  proportional=(cold * positions + prompt // 2) // prompt)[basis]
        prices.append([positions, ns])
    return prices


def resolve(config, base):
    c = config.copy()
    spec = c.pop("pricing")
    require(isinstance(spec, dict) and set(spec) - {"reuse"} == {"scope", "profile", "target"},
            "expected scope, profile, target and optional reuse")
    require(spec["scope"] == "component_estimate", "only component_estimate is available, no online price")
    profile, profile_sha = read(base, spec["profile"])
    t, target_sha = read(base, spec["target"])
    state = inspect_profile(profile, t)
    require(not state["differences"], "target mismatch " + ", ".join(state["differences"]))
    require(t.keys() == profile["target"].keys() == STACK.keys(), "unknown target dimensions")
    require(c.get("first_token") == "D" and c.get("deployment", "split") == "split",
            "requires split deployment with first_token=D")
    cap, q = t["usable_pages"], t["budget"]
    require(c.get("p") == [[cap, 1, 0, 0, q, q]] and c.get("d") == [[cap, 1, 0, 0]],
            "requires 1P1D B1, calibrated pages and budget=chunk, no manual worker prices")
    wire = c.get("wire")
    require(isinstance(wire, dict) and wire.get("page_bytes") == t["page_bytes"],
            "wire.page_bytes mismatch")
    require(wire.get("clock", "q24") in ("q24", "fractional"), "unknown wire clock")
    require(not (wire.keys() - {"page_bytes", "policy", "clock"}) and
            not (c.keys() & {"d_first_extra_ns", "p_prices_ns"}),
            "manual wire, P or D price, paths and multiple hops are excluded")
    require(c.get("cache", ["local", 0]) == ["local", 0] and not c.get("prefill_coalesce"),
            "migration and coalescing have no price")
    jobs = c.get("requests")
    require(isinstance(jobs, list) and jobs and all(isinstance(j, dict) for j in jobs), "expected requests")
    prompt = jobs[0].get("p")
    require(type(prompt) is int and all(j.get("p") == prompt and j.get("d") == t["outputs"] for j in jobs),
            "requires a common prompt width and four outputs")
    require(not any(j.get("retries") for j in jobs), "model retries can reuse private pages outside the price table")
    require("reuse" in spec or not any(j.get("keys") for j in jobs),
            "prefix reuse has no measured price, choose a reuse assumption")
    n = prompt - t["suffix"]
    def lookup(role):
        z = quote(profile, t, dict(role=role, tokens=n, wire="external"))
        require(z["status"] == "priced", f"{role} outside supported KV width or alignment ({n})")
        return z
    p, d = lookup("P"), lookup("remote")
    a, b = p["ns"], d["ns"]
    if "reuse" in spec:
        c["p_prices_ns"] = prefill_prices(profile, t, prompt, jobs, spec["reuse"], a["prefill"],
                                           c.get("key_pages", 1))
    pages = (prompt + t["page"] - 1) // t["page"]
    transfer = d["isolated_wire_reference_ns"]
    rate, wire_left = divmod(transfer, pages)
    setup = a["tail"] + a["pack"] + wire_left
    work = sum(b[k] for k in ("verify", "publish", "register", "first"))
    each, decode_left = divmod(b["decode"], t["outputs"] - 1)
    extra = work - each + decode_left
    require(min(a["prefill"], rate, each, extra) > 0, "unsupported service clock")
    last = p["service_ns"] + transfer + d["service_ns"] - b["release"]
    require(a["prefill"] + setup + pages * rate + t["outputs"] * each + extra == last,
            "inconsistent component sum")
    c.update(p=[[cap, 1, a["prefill"], 0, q, q]], d=[[cap, 1, each, 0]],
             d_first_extra_ns=extra, wire=dict(wire, setup_ns=setup, ns_per_page=rate))
    bill = dict(schema="ServeFold.pricing24/1", scope=spec["scope"], measured_online=False, unit="ns",
                pricing=spec, input_digest=digest(config), samples_digest=state["source"],
                profile_sha256=profile_sha, target_sha256=target_sha, archives=profile["sources"],
                target=t, P=p, remote=d, tokens=n, packet_bytes=d["bytes"],
                native_pages=pages, native_bytes=pages * t["page_bytes"],
                owners=dict(P=["prefill"], wire_setup=["tail", "pack", "wire_remainder"],
                            wire_pages=["transfer - wire_remainder"],
                            D_first=["verify", "publish", "register", "first", "decode_remainder"],
                            D_later=["decode - decode_remainder"], excluded=["release"]),
                isolated_ns=dict(P=a["prefill"], setup=setup, payload=rate*pages, D_first=each+extra,
                                 D_later=each*(t["outputs"]-1), excluded_after_last=b["release"],
                                 first=last-each*(t["outputs"]-1), last=last),
                clocks=dict(wire_remainder_ns=wire_left, decode_remainder_ns=decode_left,
                            d_per_round_ns=each, d_first_extra_ns=extra, ns_per_page=rate),
                execution="per physical grant, first surcharge at outputs=0, wire per actual dispatch",
                limits=["prepared components", "native packet layout", "no measured queue or overlap"])
    if "reuse" in spec:
        bill["reuse"] = dict(assumption=spec["reuse"], measured_hot=False, p_prices_ns=c["p_prices_ns"],
                             P="replace cold P price per physical grant, never add",
                             wire="fixed setup plus rate times actual PD pages",
                             D="fixed full-prompt service independent of D hits")
        bill["limits"].append("isolated_ns is the cold reference only")
    return c, bill
