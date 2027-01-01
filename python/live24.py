"""One native live24 execution. All times are integer nanoseconds."""
import argparse
import csv
import json
import os
from pathlib import Path
from prefix_ids24 import PagePaths
import subprocess

from j2_23 import need, read, save, sha, trace, write
from version20 import VERSION

BINARY = Path(__file__).resolve().parents[1] / "bin" / ("live24.exe" if os.name == "nt" else "live24")
SCHEMA = "ServeFold.live24/1"
NS = 2**63 - 1


def fields(obj, where, required, optional=""):
    need(isinstance(obj, dict), f"{where}: expected an object")
    missing = set(required.split()) - obj.keys()
    extra = obj.keys() - set((required + " " + optional).split())
    need(not missing, f"{where}: missing {sorted(missing)}")
    need(not extra, f"{where}: unsupported {sorted(extra)}")


def integer(x, field, low=0, high=NS):
    need(type(x) is int and low <= x <= high, f"{field}: expected integer in [{low},{high}]")
    return x


def array(x, field):
    need(isinstance(x, list), f"{field}: expected an array")
    return x


def workers(c, name):
    pool = array(c[name], name)
    need(1 <= len(pool) <= 1024, f"{name}: expected 1..1024 workers")
    for i, row in enumerate(pool):
        at = f"{name}[{i}]"
        n = 6 if name == "p" else 4
        need(len(array(row, at)) == n, f"{at}: expected {n} columns")
        integer(row[0], at + ".pages", 1, 10**9)
        integer(row[1], at + ".width", 1, 2048)
        integer(row[2], at + ".launch", 0, 10**9)
        integer(row[3], at + ".token", 0, 10**9)
        need(row[2] or row[3], f"{at}: a batch must advance time")
        if n == 6:
            integer(row[4], at + ".budget", row[1], 65536)
            integer(row[5], at + ".chunk", 1, 65536)
    return pool


def _request_graph(rows, width, shared_paths, packed):
    ids, paths, servers, pins = {}, PagePaths(width, packed=packed), set(), []
    jobs, plan, inputs, templates = [[1, 1, 0, 1]], [], [], []
    for i, row in enumerate(rows):
        loc = f"requests[{i}]"
        fields(row, loc, "id p d", "floor_ns keys parents tools model_timeout_ns retries retry_ns cancel_ns decoder")
        name = row["id"]
        need(isinstance(name, str) and name and name not in ids, f"{loc}.id: expected unique nonempty string")
        n = integer(row["p"], loc + ".p", 1, 524287)
        m = integer(row["d"], loc + ".d", 1, 524288 - n)
        if "decoder" in row:
            pins.append([i, integer(row["decoder"], loc + ".decoder", 0, 1023)])
        floor = integer(row.get("floor_ns", 0), loc + ".floor_ns")
        keys = array(row.get("keys", []), loc + ".keys")
        need(len(keys)*width*16 <= n, f"{loc}.keys: only complete groups of 16-token pages are shareable")
        if shared_paths is None:
            path = paths.encode(keys, loc)
        else:
            labels, compiled = shared_paths[i]
            need(keys is labels or (not keys and not labels), f"{loc}.keys: changed comparison path")
        templates.append(dict(at=0, p=n, d=m, keys=keys))
        parents = set()
        primary = -1
        for edge in array(row.get("parents", []), loc + ".parents"):
            fields(edge, loc + ".parents[]", "id", "lag_ns")
            before = edge["id"]
            need(isinstance(before, str) and before in ids and before not in parents,
                 f"{loc}.parents: expected distinct earlier IDs")
            parent = ids[before]
            parents.add(before)
            if primary < 0:
                primary = parent
            else:
                plan.append(["edge", parent, i])
            lag = integer(edge.get("lag_ns", 0), loc + ".parents[].lag_ns")
            if lag:
                plan.append(["lag", parent, i, lag])
        jobs.append([i, primary, 0 if parents else floor, n, m])
        retries = integer(row.get("retries", 0), loc + ".retries", 0, 2**31 - 1)
        retry = integer(row.get("retry_ns", 0), loc + ".retry_ns")
        if "model_timeout_ns" in row:
            timeout = integer(row["model_timeout_ns"], loc + ".model_timeout_ns")
            plan.append(["retry", i, timeout, retries, retry])
        need(not retries or "model_timeout_ns" in row, f"{loc}.retries requires model_timeout_ns")
        need(not retry or retries, f"{loc}.retry_ns requires retries")
        for j, tool in enumerate(array(row.get("tools", []), loc + ".tools")):
            at = f"{loc}.tools[{j}]"
            fields(tool, at, "server duration_ns", "timeout_ns backoff_ns")
            server = integer(tool["server"], at + ".server", 0, 2**31 - 1)
            service = integer(tool["duration_ns"], at + ".duration_ns", 1)
            limit = integer(tool["timeout_ns"], at + ".timeout_ns") if "timeout_ns" in tool else -1
            backoff = integer(tool.get("backoff_ns", 0), at + ".backoff_ns")
            need(j or not backoff, f"{at}.backoff_ns must be zero on first call")
            servers.add(server)
            plan.append(["tool", i, server, service, limit, backoff])
        cancel = -1
        if "cancel_ns" in row:
            cancel = integer(row["cancel_ns"], loc + ".cancel_ns", floor + 1)
            need(not retries, f"{loc}.cancel_ns excludes model retries")
        if packed:
            templates[-1]["pages"] = path
            inputs.append([floor, cancel, 0])
        elif shared_paths is None:
            inputs.append([floor, cancel, len(path), *path])
        else:
            if compiled[0] != floor or compiled[1] != cancel:
                compiled = compiled.copy()
                compiled[0], compiled[1] = floor, cancel
            inputs.append(compiled)
        ids[name] = i
    need(servers == set(range(len(servers))), "tools.server: number servers from zero without gaps")
    return templates, ids, jobs, [[len(servers)], *plan], inputs, pins


def compile_plan(c, *, shared_paths=None):
    return prepare(c, shared_paths=shared_paths)[:2]


def prepare(c, *, graph=None, shared_paths=None, omit_keys=False):
    fields(c, "live24", "schema p d wire requests",
           "source deployment first_token d_first_extra_ns p_prices_ns host_pages cache prefill_cache prefill_coalesce "
           "audit observability d_reservation d_order p_release route feedback_ns override slo key_pages inflight_kv decode_skip")
    need(c["schema"] == SCHEMA, f"schema: expected {SCHEMA}")
    p, d = workers(c, "p"), workers(c, "d")
    deployment = c.get("deployment", "split")
    need(deployment in ("split", "paired"), "deployment: expected split or paired")
    paired = deployment == "paired"
    need(not paired or len(p) == len(d), "deployment=paired requires equal P and D counts")
    first = c.get("first_token", "P")
    need(first in ("P", "D"), "first_token: expected P or D")
    extra = integer(c.get("d_first_extra_ns", 0), "d_first_extra_ns")
    need(not extra or (first == "D" and all(worker[1] == 1 for worker in d)),
         "d_first_extra_ns requires first_token=D and width=1 on every D")
    reservation = c.get("d_reservation", "pages")
    reception = ("pages", "slots", "step", "poll")
    need(reservation in reception, "d_reservation: expected pages, slots, step or poll")
    order = c.get("d_order", "ready")
    choices = ("ready", "reserve", "arrival")
    need(order in choices, "d_order: expected ready, reserve or arrival")
    release = c.get("p_release", "immediate")
    need(release in ("immediate", "step"), "p_release: expected immediate or step")
    w = c["wire"]
    fields(w, "wire", "page_bytes ns_per_page", "setup_ns policy hops paths clock")
    clock = w.get("clock", "q24")
    need(clock in ("q24", "fractional"), "wire.clock: expected q24 or fractional")
    page = integer(w["page_bytes"], "wire.page_bytes", 1, 2**31 - 1)
    rate = integer(w["ns_per_page"], "wire.ns_per_page", 1, 10**9)
    setup = integer(w.get("setup_ns", 0), "wire.setup_ns", 0, 10**9)
    policy = w.get("policy", "shared")
    modes = {"shared": (1, 0), "fifo": (0, 0), "pages": (1, 1), "long_first": (1, 2)}
    need(isinstance(policy, str) and policy in modes, "wire.policy: expected shared, fifo, pages or long_first")
    hops = integer(w.get("hops", 1), "wire.hops", 1, 16)
    cache = array(c.get("cache", ["local", 0]), "cache")
    names = ("local", "demand", "prefetch")
    need(len(cache) == 2 and cache[0] in names, "cache: expected [local|demand|prefetch, page_budget]")
    mode = names.index(cache[0])
    budget = integer(cache[1], "cache[1]", 0, 2**31 - 1)
    need(bool(mode) == bool(budget), "cache: use positive page budget for migration only")
    inflight = c.get("inflight_kv", "wait")
    need(inflight in ("wait", "repeat"), "inflight_kv: expected wait or repeat")
    host = integer(c.get("host_pages", 0 if inflight == "repeat" else 1), "host_pages", 0, 10**9)
    need(inflight != "repeat" or (not paired and mode == 0 and host == 0),
         "inflight_kv=repeat requires split deployment, local cache and host_pages=0")
    skip = c.get("decode_skip", "auto")
    need(skip in ("auto", "off"), "decode_skip: expected auto or off")
    audit = c.get("audit", True)
    need(type(audit) is bool, "audit: expected boolean")
    observation = c.get("observability", "full")
    need(observation in ("full", "compact", "requests"), "observability: expected full, compact or requests")
    prefill_cache = c.get("prefill_cache", False)
    need(type(prefill_cache) is bool, "prefill_cache: expected boolean")
    coalesce = c.get("prefill_coalesce", False)
    need(type(coalesce) is bool and (not coalesce or prefill_cache),
         "prefill_coalesce: expected boolean, true requires prefill_cache=true")
    route = c.get("route", "least")
    routes = ("least", "prefix", "resident")
    need(route in routes, "route: expected least, prefix or resident")
    need(route != "resident" or prefill_cache, "route=resident requires prefill_cache=true")
    delay = integer(c.get("feedback_ns", 0), "feedback_ns")
    if "slo" in c:
        fields(c["slo"], "slo", "ttft_ns e2e_ns")
        for key, value in c["slo"].items():
            integer(value, f"slo.{key}")

    rows = array(c["requests"], "requests")
    need(rows, "requests: empty workflow")
    width = integer(c.get("key_pages", 1), "key_pages", 1, 32767)
    if graph is None:
        packed = omit_keys and shared_paths is None and PagePaths.native_i32
        graph = _request_graph(rows, width, shared_paths, packed)
    templates, ids, jobs, plan, inputs, pins = graph
    # Only the workflow is common. Recheck the chosen fleet for each arm.
    p_capacity = min(x[0] for x in p)
    d_capacity = (min if paired else max)(x[0] for x in d)
    for i, t in enumerate(templates):
        n, m = t["p"], t["d"]
        need((n + 15)//16 <= p_capacity, f"requests[{i}].p: each P must fit this prompt")
        need((first == "P" and m == 1) or (n + m + 14)//16 <= d_capacity,
             f"requests[{i}].d: insufficient D context capacity")
    for i, destination in pins:
        t = templates[i]
        need(not paired and (first == "D" or t["d"] > 1),
             f"requests[{i}].decoder requires split deployment and D execution")
        need(destination < len(d), f"requests[{i}].decoder: unknown D")
        need((t["p"] + t["d"] + 14)//16 <= d[destination][0],
             f"requests[{i}].decoder: insufficient capacity")
    target = [-1, 0, -1]
    if "override" in c:
        o = c["override"]
        fields(o, "override", "id attempt p")
        need(isinstance(o["id"], str) and o["id"] in ids, "override.id: unknown logical ID")
        i = ids[o["id"]]
        target = [i, integer(o["attempt"], "override.attempt", 0, rows[i].get("retries", 0)),
                  integer(o["p"], "override.p", 0, len(p)-1)]
    files = {
        "jobs.cfg": jobs,
        "plan.cfg": plan,
        "flow.cfg": [[delay, routes.index(route), *target, int(paired)], *inputs],
        "cluster.cfg": [[len(p), len(d), setup, rate, 1, 1, "least"], *p, *d, [1]],
        "wire.cfg": [[page, host, setup, rate, *modes[policy], 0, 0, hops, mode, budget, int(audit)],
                     [0, 0], [0, 0]],
    }
    if pins:
        files["decoders.cfg"] = [[len(pins)], *pins]
    if first == "D":
        files["first_token.cfg"] = [[1]]
    if extra:
        files["d_first_extra.cfg"] = [[extra]]
    if "p_prices_ns" in c:
        prices = array(c["p_prices_ns"], "p_prices_ns")
        need(prices and len(p) == 1 and p[0][1] == 1 and min(p[0][4:]) >= max(r["p"] for r in rows),
             "p_prices_ns requires a nonempty table and one width-1 P without chunking")
        previous = 0
        for item in prices:
            need(len(array(item, "p_prices_ns[]")) == 2, "p_prices_ns[]: expected [positions, ns]")
            previous = integer(item[0], "p_prices_ns.positions", previous+1, 65536)
            integer(item[1], "p_prices_ns.duration", 1)
        files["p_prices.cfg"] = [[len(prices)], *prices]
    if prefill_cache:
        files["prefill_cache.cfg"] = [[1]]
    if coalesce:
        files["prefill_coalesce.cfg"] = [[1]]
    if skip == "off":
        files["no_skip.cfg"] = [[1]]
    if observation == "compact":
        files["compact.cfg"] = [[1]]
    if observation == "requests":
        files["requests.cfg"] = [[1]]
    if reservation != "pages":
        files["d_slots.cfg"] = [[reception.index(reservation)]]
    if order != "ready":
        files["d_order.cfg"] = [[choices.index(order)]]
    if release == "step":
        files["p_release.cfg"] = [[1]]
    if inflight == "repeat":
        files["inflight_kv.cfg"] = [[1]]
    if clock == "fractional":
        files["wire_clock.cfg"] = [[1]]
    if "paths" in w:
        paths_cfg = w["paths"]
        fields(paths_cfg, "wire.paths", "groups prices")
        groups = array(paths_cfg["groups"], "wire.paths.groups")
        prices = array(paths_cfg["prices"], "wire.paths.prices")
        need(len(groups) == len(p) and all(len(array(g, "wire.paths.groups[]")) == len(d) for g in groups),
             "wire.paths.groups: expected one row per P and column per D")
        need(all(type(k) is int for g in groups for k in g) and
             {k for g in groups for k in g} == set(range(len(prices))),
             "wire.paths.groups: number all groups from zero without gaps")
        for t in prices:
            integer(t, "wire.paths.prices[]", 1)
        files["paths.cfg"] = [[len(prices)], prices, *groups]
    return templates, files, graph


def table(path, rows):
    with path.open("x", encoding="utf8", newline="") as f:
        out = csv.DictWriter(f, fieldnames=list(rows[0]))
        out.writeheader()
        out.writerows(rows)


def required_time(row, ends):
    at = row.get("floor_ns", 0)
    for edge in row.get("parents", []):
        parent = ends[edge["id"]]
        if parent < 0:
            return -1
        at = max(at, parent + edge.get("lag_ns", 0))
    return at


def prefill_usage(c, work, dispatched, reservations, physical):
    """Compare dispatch hints, actual P work, and independent D registration per attempt."""
    def stream(name):
        with (work / (name + ".csv")).open(encoding="ascii", newline="") as src:
            yield from csv.DictReader(src)

    need((work / "prefill_cache.csv").is_file(), "prefill_cache requires native P residency receipts")
    coalesce = c.get("prefill_coalesce", False)
    shares = [0] * len(dispatched)
    if coalesce:
        need((work / "batch_share.csv").is_file(), "prefill_coalesce requires native batch_share.csv")
        for span in stream("batch_share"):
            shares[int(span["id"])] += int(span["pages"])
    admit, evictions, hints = {}, 0, {}
    for event in stream("prefill_cache"):
        evictions += int(event["evicted_pages"])
        if event["event"] == "admit":
            admit[int(event["id"])] = event
    for view in stream("visible"):
        j = int(view["dispatch_id"])
        if view["p"] == dispatched[j]["actual_p"]:
            hints[j] = int(view["affinity_pages"])
    reported = [-1] * len(dispatched)
    if c.get("route") == "resident":
        for view in stream("resident"):
            j = int(view["dispatch_id"])
            if view["p"] == dispatched[j]["actual_p"]:
                reported[j] = int(view["resident_pages"])
    computed = [0] * len(dispatched)
    if c.get("observability") == "compact":
        for job in stream("work"):
            computed[int(job["id"])] = int(job["p_tokens"])
    else:
        # Native integer table. Skip decode grants without building row dicts.
        with (work / "grants.csv").open("rb") as src:
            need(src.readline().rstrip(b"\r\n") == b"batch,stage,worker,start_ns,id,tokens,past,outputs",
                 "unexpected grants.csv schema")
            for line in src:
                _, stage, rest = line.split(b",", 2)
                if stage == b"0":
                    _, _, job, tokens, _ = rest.split(b",", 4)
                    computed[int(job)] += int(tokens)
    registered = {int(x["id"]): x for x in reservations}
    rows = []
    for j, a in enumerate(dispatched):
        r = c["requests"][int(a["id"])]
        entry = admit.get(j)
        dst = registered.get(j)
        reused = int(entry["reused_pages"]) if entry else 0
        pooled = int(entry["batch_pages"]) if entry and coalesce else 0
        need(pooled == shares[j] and 0 <= reused <= reused + pooled <= (r["p"] - 1)//16,
             f"invalid prefill reuse at dispatch {j}")
        if "finish_ns" in physical[j]:
            need(entry and computed[j] + 16*(reused + pooled) == r["p"], f"unaccounted P work at dispatch {j}")
        rows.append(dict(id=r["id"], row=a["id"], attempt=a["attempt"], dispatch_id=j,
                         p=a["actual_p"], d=physical[j]["d"], prompt=r["p"],
                         affinity_pages=hints[j], resident_pages=reported[j],
                         admit_ns=entry["time_ns"] if entry else -1,
                         lookup_pages=int(entry["lookup_pages"]) if entry else -1,
                         reused_pages=reused, batch_pages=pooled, computed_tokens=computed[j],
                         d_hit_pages=int(dst["hit_pages"]) if dst else -1,
                         pd_pages=int(dst["pd_pages"]) if dst else -1))
    table(work / "prefill.csv", rows)
    return dict(prefill_tokens=sum(computed), prefill_evicted_pages=evictions, prefill_batch_pages=sum(shares),
                prefill_reused_pages=sum(x["reused_pages"] for x in rows))


def charges(c, work):
    extra = c.get("d_first_extra_ns", 0)
    prices = dict(c.get("p_prices_ns", []))
    quoted = 0
    billed = set()
    with (work / "charges.csv").open(encoding="ascii", newline="") as f:
        for row in csv.DictReader(f):
            first = extra and row["stage"] == "1" and row["outputs"] == "0"
            amount = int(row["first_extra_ns"])
            need(amount == (extra if first else 0), f"incorrect first-token charge at batch {row['batch']}")
            if first:
                need(row["id"] not in billed, f"duplicate D charge at dispatch {row['id']}")
                billed.add(row["id"])
            quote = int(row["p_quote_ns"])
            expected = prices.get(int(row["positions"])) if prices and row["stage"] == "0" else 0
            need(quote == expected, f"incorrect P price at batch {row['batch']}")
            quoted += quote
            need(int(row["launch_ns"]) + int(row["position_ns"]) + amount + quote == int(row["compute_ns"])
                 == int(row["compute_end_ns"]) - int(row["start_ns"]),
                 f"unbalanced compute charge at batch {row['batch']}")
    return dict(d_first_extra_ns=extra, d_first_charged=len(billed), d_first_total_ns=extra * len(billed),
                p_quoted_ns=quoted)


def request_totals(c, rows, drain):
    need(int(drain["submitted"]) == len(rows), "requests dispatch count mismatch")
    by_kind = {k:int(drain[k + "_bytes"]) for k in ("pd", "write", "read", "migration")}
    totals = dict(hit_pages=sum(int(r["hit_pages"]) for r in rows if int(r["reserve_ns"]) >= 0),
                  dma_bytes=sum(by_kind.values()), dma_by_kind=by_kind,
                  migrated_hit_pages=int(drain["migrated_hit_pages"]), drain_ns=int(drain["time_ns"]))
    if c.get("prefill_cache"):
        for r in rows:
            prompt = c["requests"][int(r["id"])]["p"]
            reused = int(r["reused_pages"]) + int(r["batch_pages"])
            need(0 <= reused <= (prompt - 1)//16 and
                 (int(r["finish_ns"]) < 0 or int(r["p_tokens"]) + 16*reused == prompt),
                 f"unaccounted P work at dispatch {r['dispatch_id']}")
        totals.update(prefill_tokens=sum(int(r["p_tokens"]) for r in rows),
                      prefill_evicted_pages=int(drain["prefill_evicted_pages"]),
                      prefill_batch_pages=sum(int(r["batch_pages"]) for r in rows),
                      prefill_reused_pages=sum(int(r["reused_pages"]) for r in rows))
    if c.get("d_reservation") in ("step", "poll"):
        totals["ack_wait_ns"] = int(drain["ack_wait_ns"])
    if c.get("p_release") == "step":
        totals["source_wait_ns"] = int(drain["source_wait_ns"])
    return totals


def detail_totals(c, work, records, dispatched, physical):
    reservations, commands = records("reservations"), records("commands")
    by_kind = dict.fromkeys(("pd", "write", "read", "migration"), 0)
    kinds = tuple(by_kind)
    for command in commands:
        by_kind[kinds[int(command["kind"])]] += int(command["bytes"])
    migrated = sum(int(x["pages"]) for x in records("origins") if x["kind"] == "3")
    observation = c.get("observability", "full")
    if observation == "compact":
        need((work / "drain.csv").is_file(), "observability=compact requires native drain.csv")
        drain, = records("drain")
        drain_ns = int(drain["time_ns"])
        need(int(drain["submitted"]) == len(dispatched), "compact dispatch count mismatch")
    else:
        with (work / "frames.csv").open(encoding="ascii") as frames:
            for last in frames:
                pass
        drain_ns = int(last.partition(",")[0])
    prefill = prefill_usage(c, work, dispatched, reservations, physical) if c.get("prefill_cache") else {}
    confirmation = {}
    if c.get("d_reservation") in ("step", "poll"):
        receipts = records("acknowledged")
        confirmation["ack_wait_ns"] = sum(int(x["ack_ns"]) - int(x["received_ns"]) for x in receipts)
    if c.get("p_release") == "step":
        holds = records("source_ack")
        confirmation["source_wait_ns"] = sum(int(x["unlock_ns"]) - int(x["ack_ns"]) for x in holds)
    return dict(hit_pages=sum(int(x["hit_pages"]) for x in reservations),
                dma_bytes=sum(by_kind.values()), dma_by_kind=by_kind, migrated_hit_pages=migrated,
                drain_ns=drain_ns, **prefill, **confirmation)


def summarize(c, work, *, attempts=None):
    def records(name):
        return read(work / (name + ".csv"))

    nodes, dispatched = records("nodes"), records("dispatch")
    models = records("models")
    observation = c.get("observability", "full")
    if observation == "requests":
        identities = terminals = records("attempts")
        physical = {int(x["dispatch_id"]): x for x in terminals}
        requests = [x for x in terminals if x["finish_ns"] != "-1"]
    else:
        identities = records("identity")
        requests = records("requests")
        terminals = requests + records("cancelled")
        physical = {int(x["id"]): x for x in terminals}
    if c.get("first_token") == "D":
        need(all(int(x["d"]) >= 0 and 0 <= int(x["decode_ns"]) < int(x["first_ns"]) for x in requests),
             "first_token=D requires first-token retirement on D")
    if attempts is not None:
        attempts.update(dispatch=dispatched, models=models, physical=physical)
    need(len(terminals) == len(physical) == len(models) == len(dispatched) == len(identities),
         "physical attempt count mismatch")
    latest, overrides = {}, 0
    for j, (a, m, receipt) in enumerate(zip(dispatched, models, identities)):
        i = int(a["id"])
        need(all(a[key] == m[key] == receipt[key] for key in ("dispatch_id", "id", "attempt"))
             and int(a["dispatch_id"]) == j and int(a["attempt"]) == latest.get(i, (-1,))[0] + 1,
             f"identity mismatch at dispatch {j}")
        x = physical[j]
        finish = x["finish_ns"] if x.get("finish_ns", "-1") != "-1" else x["released_ns"]
        need(x["p"] == a["actual_p"] and m["finish_ns"] == finish,
             f"terminal mismatch at dispatch {j}")
        latest[i] = (int(a["attempt"]), j)
        overrides += a["action"] == "override"
    slo = c.get("slo")
    logical, outcomes, released = [], {}, {}
    need(len(nodes) == len(c["requests"]), "logical request count mismatch")
    for i, (r, node) in enumerate(zip(c["requests"], nodes)):
        name, result = r["id"], node["result"]
        need(int(node["id"]) == i and result != "pending", f"unfinished node {name}")
        outcomes[result] = outcomes.get(result, 0) + 1
        attempt, j = latest.get(i, (-1, -1))
        x = physical.get(j)
        first = int(x["first_ns"]) if x else -1
        arrival, end = int(node["arrival_ns"]), int(node["end_ns"])
        ready = required_time(r, released)
        need(ready == arrival and (arrival < 0) == (j < 0) == (result == "skipped"),
             f"release mismatch at {name}")
        released[name] = end if result == "success" else -1
        ttft = first - arrival if first >= 0 else -1
        e2e = end - arrival if arrival >= 0 else -1
        passed = "" if slo is None else int(result == "success" and 0 <= ttft <= slo["ttft_ns"]
                                            and 0 <= e2e <= slo["e2e_ns"])
        logical.append(dict(id=name, row=i, attempt=attempt, dispatch_id=j, arrival_ns=arrival,
                            first_ns=first, end_ns=end, result=result, p=int(x["p"]) if x else -1,
                            d=int(x["d"]) if x else -1, ttft_ns=ttft, e2e_ns=e2e, passed=passed))
    table(work / "logical.csv", logical)
    if observation == "requests":
        drain, = records("drain")
        totals = request_totals(c, terminals, drain)
    else:
        totals = detail_totals(c, work, records, dispatched, physical)
    inflight = c.get("inflight_kv", "wait")
    host_pages = c.get("host_pages", 0 if inflight == "repeat" else 1)
    if inflight == "repeat":
        need((work / "inflight.csv").is_file(), "repeat requires native inflight.csv")
        receipt, = records("inflight")
        merged = int(receipt["merged_pages"])
        need(receipt["policy"] == inflight and int(receipt["host_pages"]) == host_pages and
             0 <= merged * c["wire"]["page_bytes"] <= totals["dma_by_kind"]["pd"],
             "inflight receipt disagrees with policy or physical PD bytes")
        totals["merged_pages"] = merged
    return dict(status="complete", version=VERSION, schema=SCHEMA, config_sha256=sha(work / "config.json"),
                deployment=c.get("deployment", "split"), first_token=c.get("first_token", "P"),
                d_reservation=c.get("d_reservation", "pages"), p_release=c.get("p_release", "immediate"),
                d_order=c.get("d_order", "ready"),
                wire_clock=c["wire"].get("clock", "q24"),
                inflight_kv=inflight, host_pages=host_pages, decode_skip=c.get("decode_skip", "auto"),
                route=c.get("route", "least"), observability=observation, audit=c.get("audit", True),
                logical=len(nodes), dispatched=len(dispatched), outcomes=outcomes,
                completed=outcomes.get("success", 0), cancelled=outcomes.get("cancelled", 0),
                skipped=outcomes.get("skipped", 0), tool_attempts=len(records("tools")),
                override_applied=bool(overrides), passed=sum(x["passed"] for x in logical) if slo else None,
                **totals,
                **(charges(c, work) if c.get("d_first_extra_ns") or c.get("p_prices_ns") else {})), logical


def write_input(out, templates, flow, binary, *, omit_keys=False, grouped=False):
    if omit_keys:
        # KVT holds the actual page keys. Least never probes a second routing copy.
        import struct
        packed = "pages" in templates[0]
        paths = (t["pages"] for t in templates) if packed else (r for r in flow[1:] if r[2])
        count = 1 + max((path[-1] for path in paths if path), default=-1)
        with (out / "requests.kvt").open("xb") as dst:
            dst.write(struct.pack("<4siii", b"KVT1", 1, count, count))
            dst.write(struct.pack("<i", 1) * count)
            dst.write(struct.pack("<i", len(templates)))
            for t, r in zip(templates, flow[1:], strict=True):
                n = len(t["pages"]) if packed else r[2]
                dst.write(struct.pack("<q5i", t["at"], t["p"], t["d"], -1, 0, n))
                dst.write(t["pages"] if packed else struct.pack(f"<{n}i", *r[3:]))
        write(out / "flow.cfg", [flow[0], *([r[0], r[1], 0] for r in flow[1:])])
    elif binary.stem == "live24-fast":
        from encode24 import trace24
        trace24(out, templates, flow)
    else:
        if grouped:
            templates = [dict(t, keys=r[3:]) for t, r in zip(templates, flow[1:], strict=True)]
        trace(out / "requests.kvt", templates)
        write(out / "flow.cfg", flow)


def execution_config(out, c, binary):
    if c.get("observability") == "requests":
        (out / "config.json").write_text(json.dumps(c, separators=(",", ":"), ensure_ascii=False) + "\n",
                                         encoding="utf8")
    elif binary.stem == "live24-fast":
        from encode24 import config24
        config24(out / "config.json", c)
    else:
        save(out / "config.json", c)


def execute(c, out, *, binary, shared_paths=None, workload=None, attempts=None):
    omit = c.get("observability") == "requests" and c.get("route", "least") == "least"
    graph = workload.graph if workload is not None and c["requests"] is workload.rows else None
    templates, files, _ = prepare(c, shared_paths=shared_paths, graph=graph, omit_keys=omit)
    out.mkdir(parents=True)
    if graph is not None and c.get("observability") == "requests":
        workload.write_config(out, c)
    else:
        execution_config(out, c, binary)
    flow = files.pop("flow.cfg")
    if workload is not None:
        workload.write(out, flow, omit, files)
    else:
        write_input(out, templates, flow, binary, omit_keys=omit, grouped=c.get("key_pages", 1) > 1)
    for name, rows in files.items():
        write(out / name, rows)
    proc = subprocess.run([str(binary)], cwd=out, capture_output=True, text=True)
    if proc.returncode:
        reason = proc.stderr.strip() or f"live24 exited {proc.returncode}"
        save(out / "failure.json", dict(status="failed", error=reason, version=VERSION))
        raise RuntimeError(reason)
    result, logical = summarize(c, out, attempts=attempts)
    save(out / "summary.json", result)
    return result, logical


def arrivals(c, logical):
    # Keep all template indices and prefix paths. Freeze first dispatch only.
    result = []
    for row, x in zip(c["requests"], logical):
        at = int(x["arrival_ns"])
        need(at >= 0, f"compare: base has no arrival for {row['id']}")
        fixed = dict(row, floor_ns=at)
        fixed.pop("parents", None)
        result.append(fixed)
    return dict(c, requests=result)


def barrier(row, observed, ends):
    ready = required_time(row, ends)
    # A completed frozen child cannot repair an unreachable ancestor.
    ends[row["id"]] = observed["end_ns"] if ready >= 0 and observed["result"] == "success" else -1
    start = observed["arrival_ns"]
    return ready, ("blocked" if ready < 0 else "early" if start < ready else
                   "late" if start > ready else "on_time")


def compare(c, out, *, binary):
    need("override" in c, "compare=true requires one override")
    shared_paths = None
    if binary.stem == "live24-fast":
        # The controlled arms copy rows shallowly and only replace release
        # constraints or the override. Their page-label lists are immutable.
        templates, files = compile_plan(c)
        shared_paths = list(zip((t["keys"] for t in templates), files["flow.cfg"][1:], strict=True))
        del templates, files
    else:
        compile_plan(c)
    base = c.copy()
    del base["override"]
    out.mkdir(parents=True)
    execution_config(out, dict(c, compare=True), binary)
    arms = {}
    arms["base"], orig = execute(base, out / "base", binary=binary, shared_paths=shared_paths)
    fixed = arrivals(c, orig)
    arms["live"], actual = execute(c, out / "live", binary=binary, shared_paths=shared_paths)
    arms["frozen"], stale = execute(fixed, out / "frozen", binary=binary, shared_paths=shared_paths)
    rows, ends = [], {}
    for r, b, a, f in zip(c["requests"], orig, actual, stale):
        name = r["id"]
        need(name == b["id"] == a["id"] == f["id"], "cross-arm logical ID mismatch")
        ready, state = barrier(r, f, ends)
        row = dict(id=name, frozen_required_ns=ready, frozen_barrier=state)
        for label, x in zip(("base", "live", "frozen"), (b, a, f)):
            for key in ("arrival_ns", "dispatch_id", "attempt", "p", "d", "first_ns", "end_ns",
                        "result", "ttft_ns", "e2e_ns", "passed"):
                row[f"{label}_{key}"] = x[key]
        rows.append(row)
    table(out / "comparison.csv", rows)
    def changes(left, right, key):
        return [a["id"] for a, b in zip(left, right) if a[key] != b[key]]
    result = dict(status="complete", schema=SCHEMA, version=VERSION, arms=arms,
                  config_sha256=sha(out / "config.json"),
                  freeze="base first logical arrivals; model and tool retries remain live",
                  changed_arrivals=changes(orig, actual, "arrival_ns"),
                  changed_slo=changes(orig, actual, "passed"),
                  frozen_slo_disagreement=changes(stale, actual, "passed"),
                  frozen_barrier_misses=[x["id"] for x in rows if x["frozen_barrier"] != "on_time"])
    save(out / "summary.json", result)
    return result


def read_config(config):
    return config.copy() if isinstance(config, dict) else json.loads(Path(config).read_text(encoding="utf-8-sig"))


def run(config, out, *, binary=BINARY):
    c = read_config(config)
    need(isinstance(c, dict), "live24: expected an object")
    comparison = c.pop("compare", False)
    need(type(comparison) is bool, "compare: expected boolean")
    if "pricing" in c:
        need(not comparison and not isinstance(config, dict), "pricing requires a single live24 file")
        from priced24 import resolve
        c, bill = resolve(c, Path(config).parent)
        result = execute(c, Path(out), binary=Path(binary).resolve())[0]
        save(Path(out) / "pricing.json", bill)
        return result
    if comparison:
        return compare(c, Path(out), binary=Path(binary).resolve())
    return execute(c, Path(out), binary=Path(binary).resolve())[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.config, args.out), ensure_ascii=False))
