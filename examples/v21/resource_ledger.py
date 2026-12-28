"""Offline, single-arm C27a/C28 accounting for small materialized PD-flow records."""
import csv
from collections import Counter, defaultdict
from pathlib import Path


class Mismatch(ValueError):
    def __init__(self, table, key, time_ns, field, expected, actual):
        self.detail = dict(table=table, key=key, time_ns=time_ns, field=field,
                           expected=expected, actual=actual)
        super().__init__(self.detail)


class Checks:
    """Rows are grouped by kind in the driver. Retain the earliest observable error."""
    def __init__(self):
        self.first = None

    def eq(self, table, key, t, field, want, got):
        if want != got and (self.first is None or t < self.first.detail["time_ns"]):
            self.first = Mismatch(table, key, t, field, want, got)

    def finish(self):
        if self.first is not None:
            raise self.first

    def index(self, rows, table, fields, clock):
        out = {}
        for r in rows:
            key = tuple(r[k] for k in fields)
            if len(key) == 1:
                key = key[0]
            self.eq(table, key, r[clock], "unique", True, key not in out)
            out.setdefault(key, r)
        return out


def _pages(n):
    return (n + 15) // 16


def _rows(rows):
    # Convert CSV decimal integers without rounding measurements through float.
    for row in rows:
        yield {k: int(v) if isinstance(v, str) and v.removeprefix("-").isdecimal() else v
               for k, v in row.items()}


def _config(lines, borrow):
    rows = iter(line.split() for line in lines if line.strip())
    np, nd = map(int, next(rows)[:2])
    caps = {(kind, i): int(next(rows)[0]) for kind, n in (("P", np), ("D", nd))
            for i in range(n)}
    limits = {}
    for i, floor, limit in borrow:
        if (i in limits or ("D", i) not in caps or floor < 0 or
                not 0 < limit <= caps["P", i] - floor):
            raise ValueError(f"invalid pool policy for worker {i}")
        limits[i] = limit
    return caps, limits


def _physical(rows, q, caps, drain):
    # All counters are arm-local. Project dispatch, admission, reserve, release
    # and retire into deltas before comparing any end-of-timestamp snapshot.
    dispatch = q.index(rows["dispatches"], "dispatches", ("dispatch_id",), "arrival_ns")
    done = q.index(rows["requests"], "requests", ("id",), "finish_ns")
    stop = q.index(rows["cancelled"], "cancelled", ("id",), "released_ns")
    reserve = q.index(rows["reservations"], "reservations", ("id",), "time_ns")
    cmd = q.index(rows["commands"], "commands", ("serial",), "queued_ns")
    rounds = q.index(rows["rounds"], "rounds", ("round",), "start_ns")
    admission = {}
    for g in rows["grants"]:
        if g["round"] not in rounds:
            q.eq("rounds", g["round"], dispatch.get(g["id"], {}).get("arrival_ns", 0),
                 "round for grant", True, False)
            continue
        batch = rounds[g["round"]]
        if batch["stage"] == "P" and g["past"] == 0:
            k, t = g["id"], batch["start_ns"]
            q.eq("grants", k, t, "first P grant", True, k not in admission)
            admission[k] = t
    expected, observed = Counter(), Counter()
    delta, admits = defaultdict(Counter), Counter()
    attempts, terminal, inbound = {}, {}, defaultdict(dict)
    for k in (done.keys() | stop.keys() | reserve.keys() | admission.keys()) - dispatch.keys():
        q.eq("dispatches", k, 0, "owner", True, False)
    for k, r in dispatch.items():
        t, p = r["arrival_ns"], r["actual_p"]
        q.eq("dispatches", k, t, "worker", True, ("P", p) in caps)
        ident = r["id"], r["attempt"]
        q.eq("dispatches", k, t, "unique model attempt", True, ident not in attempts)
        attempts[ident] = k
        end = stop[k]["released_ns"] if k in stop else done[k]["finish_ns"] if k in done else drain
        terminal[k] = end
        q.eq("requests/cancelled", k, end, "terminal count", 1, int(k in done) + int(k in stop))
        q.eq("dispatches", k, t, "lifetime", True, 0 <= t <= end <= drain)
        if k in stop:
            q.eq("cancelled", k, end, "deadline", True, t < stop[k]["requested_ns"] <= end)
        if k in done:
            q.eq("requests", k, done[k]["admit_ns"], "admit_ns",
                 done[k]["admit_ns"], admission.get(k))
        if k in stop or k in done:
            q.eq("dispatches", k, t, "actual_p", p, (stop.get(k) or done[k])["p"])
        expected[t, "dispatch", k, -1] += 1
        delta[t]["out", p] += 1
    for (logical, attempt), k in attempts.items():
        if attempt:
            prev = attempts.get((logical, attempt-1))
            t = dispatch[k]["arrival_ns"]
            q.eq("dispatches", k, t, "previous attempt released", True,
                 prev is not None and terminal[prev] <= t and prev != k)

    for serial, c in cmd.items():
        k, d, pages = c["id"], c["d"], c["pages"]
        a, b, kind = c["queued_ns"], c["end_ns"], c["kind"]
        q.eq("commands", serial, a, "lifetime", True,
             0 <= a <= c["start_ns"] < b <= drain and pages > 0)
        q.eq("commands", serial, a, "owner", True,
             k in dispatch and ("D", d) in caps and dispatch[k]["arrival_ns"] <= a <= terminal[k])
        expected[a, "issue", k, serial] += 1
        expected[b, "retire", k, serial] += 1
        if kind in ("pd", "read"):
            q.eq("commands", serial, a, "unique inbound", True, kind not in inbound[k])
            inbound[k][kind] = c
            q.eq("commands", serial, a, "reservation", (a, d),
                 (reserve[k]["time_ns"], reserve[k]["d"]) if k in reserve else None)
            q.eq("commands", serial, b, "before release", True, b <= terminal.get(k, -1))
        if kind in ("write", "read", "migration"):
            # The write source remains charged even after its triggering job exits.
            delta[a][kind, d] += pages
            delta[b][kind, d] -= pages
        elif kind != "pd":
            raise ValueError(f"unknown DMA kind {kind}")

    for k, job in dispatch.items():
        p, pages, end = job["actual_p"], _pages(job["prompt"]), terminal[k]
        unlock = end
        if k in reserve:
            r = reserve[k]
            a, d = r["time_ns"], r["d"]
            q.eq("reservations", k, a, "placement", True,
                 r["p"] == p and ("D", d) in caps and admission.get(k, drain+1) <= a <= end)
            q.eq("reservations", k, a, "prompt_pages", pages, r["prompt_pages"])
            q.eq("reservations", k, a, "partition", pages,
                 r["hit_pages"] + r["restored_pages"] + r["pd_pages"])
            expected[a, "reserve", k, -1] += 1
            for kind, field in (("pd", "pd_pages"), ("read", "restored_pages")):
                q.eq("reservations", k, a, field, r[field], inbound[k].get(kind, {}).get("pages", 0))
            unlock = inbound[k].get("pd", {}).get("end_ns", a)
            ready = max([a] + [c["end_ns"] for c in inbound[k].values()])
            if k not in stop or stop[k]["requested_ns"] > ready:
                expected[ready, "publish", k, -1] += 1
            else:
                q.eq("cancelled", k, ready, "released_ns", ready, end)
            if k in done:
                q.eq("requests", k, ready, "reserve/ready", (a, ready),
                     (done[k]["reserve_ns"], done[k]["ready_ns"]))
        expected[unlock, "unlock", k, -1] += 1
        delta[unlock]["out", p] -= 1
        if k in admission:
            start = admission[k]
            q.eq("grants", k, start, "P lifetime", True, job["arrival_ns"] <= start <= unlock)
            admits[start, p] += pages
            delta[start]["used", p] += pages
            if k in reserve:
                delta[reserve[k]["time_ns"]]["used", p] -= pages - reserve[k]["pd_pages"]
                pages = reserve[k]["pd_pages"]
            delta[unlock]["used", p] -= pages

    for seq, e in enumerate(rows["timeline"]):
        k, t, name = e["dispatch_id"], e["time_ns"], e["event"]
        q.eq("timeline", k, t, "seq", seq, e["seq"])
        q.eq("timeline", k, t, "dispatch_id", attempts.get((e["id"], e["attempt"])), k)
        if name in ("dispatch", "reserve", "issue", "retire", "unlock", "publish"):
            observed[t, name, k, e["serial"]] += 1
            if name == "unlock" and k in dispatch:
                q.eq("timeline", k, t, "unlock P", dispatch[k]["actual_p"], e["p"])
    for event in sorted(expected.keys() | observed.keys()):
        t, name, k, serial = event
        q.eq("timeline", (k, serial), t, name, expected[event], observed[event])
    return dispatch, terminal, reserve, cmd, stop, delta, admits


def _host(rows, q, commands, stop):
    # A read command can own several whole keys. A write can outlive the
    # request that displaced its key. Neither is owned by the next retry.
    reads = defaultdict(dict)
    for r in rows["restores"]:
        s, key, t = r["serial"], r["key"], r["time_ns"]
        c = commands.get(s)
        q.eq("restores", (s, key), t, "owner", ("read", r["id"], r["d"], t),
             (c["kind"], c["id"], c["d"], c["queued_ns"]) if c else None)
        q.eq("restores", (s, key), t, "unique key", True, key not in reads[s])
        reads[s][key] = r["pages"]
    until, readable = {}, {}
    for c in sorted(commands.values(), key=lambda x: (x["queued_ns"], x["serial"])):
        kind, s, k = c["kind"], c["serial"], c["id"]
        if kind not in ("read", "write"):
            continue
        a, b = c["queued_ns"], c["end_ns"]
        keys = reads[s] if kind == "read" else {c["key"]: c["pages"]}
        q.eq("commands", s, a, "locked pages", c["pages"], sum(keys.values()))
        for key, pages in keys.items():
            owner = c["d"], key
            q.eq("commands", (s, *owner), a, "previous host lock released", True,
                 until.get(owner, -1) <= a)
            until[owner] = b
            if kind == "write":
                readable[owner] = pages
            else:
                q.eq("restores", (s, *owner), a, "written pages", pages, readable.get(owner))
                if k not in stop or stop[k]["requested_ns"] > b:
                    readable.pop(owner, None)


def _outcomes(rows, q, dispatch, terminal, stop, drain):
    models = q.index(rows["models"], "models", ("dispatch_id",), "finish_ns")
    races = q.index(rows.get("race", ()), "race", ("dispatch_id",), "decision_ns")
    pending = Counter((r["time_ns"], r["dispatch_id"]) for r in rows["timeline"]
                      if r["event"] == "cancel_request")
    logical = {(r["id"], r["attempt"]): k for k, r in dispatch.items()}
    for k in sorted(dispatch.keys() | models.keys()):
        m = models.get(k)
        t = terminal.get(k, drain)
        if not m or k not in dispatch:
            q.eq("models", k, t, "matched dispatch", True, False)
            continue
        job = dispatch[k]
        q.eq("models", k, t, "model attempt", (job["id"], job["attempt"], job["arrival_ns"], t),
             (m["id"], m["attempt"], m["arrival_ns"], m["finish_ns"]))
        q.eq("models", k, t, "cancelled", k in stop, m["result"] == "cancelled")
        if job["attempt"]:
            prev = logical.get((job["id"], job["attempt"]-1))
            q.eq("models", k, job["arrival_ns"], "retryable predecessor", True,
                 prev in models and models[prev]["result"] in ("model_failure", "model_timeout"))
    for k, r in races.items():
        t, due = r["decision_ns"], r["requested_ns"]
        q.eq("race", k, t, "live peer", True, k in dispatch and
             dispatch[k]["id"] == r["id"] != r["first_success"] and
             dispatch[k]["arrival_ns"] <= t < terminal[k] and t < due)
        q.eq("race", k, t, "one cancel request", 1, pending.pop((t, k), 0))
        # A peer finishing strictly before the due time consumes no cancel.
        # A tie in generation mode cancels before the last token commits.
        if k in terminal:
            q.eq("race", k, min(terminal[k], due), "effective deadline",
                 due if due <= terminal[k] else None, stop.get(k, {}).get("requested_ns"))
    for (t, k), count in pending.items():
        q.eq("race", k, t, "unmatched request", 0, count)
    return len(races)


def _steps(rows, q, dispatch, terminal, reserve, stop, delta):
    fields = ("dispatch_id", "step")
    grants = q.index(rows["staged"], "staged", fields, "time_ns")
    steps = q.index(rows["steps"], "steps", fields, "time_ns")
    sizes = {k: r["full_pages"] for k, r in reserve.items()}
    past = {k: d["prompt"] for k, d in dispatch.items()}
    last = {k: r["time_ns"] for k, r in reserve.items()}
    for r in rows["commands"]:
        if r["kind"] in ("read", "pd") and r["id"] in last:
            last[r["id"]] = max(last[r["id"]], r["end_ns"])
    for k, r in reserve.items():
        delta[r["time_ns"]]["extent", r["d"]] += sizes[k]
    projected = Counter()
    for key in sorted(grants.keys() | steps.keys()):
        k, i = key
        if key not in grants or key not in steps:
            table = "staged" if key not in grants else "steps"
            q.eq(table, key, (grants.get(key) or steps[key])["time_ns"], "present", True, False)
            continue
        g, s = grants[key], steps[key]
        a, b, d = g["time_ns"], s["time_ns"], s["d"]
        if k not in reserve or k not in dispatch:
            q.eq("staged", key, a, "reserved", True, False)
            continue
        n, width, emitted = past[k], g["granted"], s["emitted"]
        before, peak, after = _pages(n), _pages(n+width), _pages(n+emitted)
        q.eq("staged", key, a, "sequence", True, (i == 0 or (k, i-1) in steps)
             and last[k] <= a < b <= terminal[k] and width > 0)
        q.eq("staged", key, a, "worker/before/staged", (reserve[k]["d"], before, peak),
             (g["d"], g["pages_before"], g["pages_staged"]))
        q.eq("steps", key, b, "grant", (dispatch[k]["id"], dispatch[k]["attempt"], g["d"],
             a, n, width, before, peak, after),
             tuple(s[f] for f in ("id", "attempt", "d", "start_ns", "past", "granted",
                                   "pages_before", "pages_staged", "pages_after")))
        cancelled = k in stop and stop[k]["requested_ns"] <= b
        q.eq("steps", key, b, "cancelled", int(cancelled), s["cancelled"])
        q.eq("steps", key, b, "returned", width - emitted, s["returned"])
        q.eq("steps", key, b, "commit", True, 0 <= emitted <= width and
             (not cancelled or (emitted == 0 and b == terminal[k] and s["terminal"] == 1)))
        if s["terminal"]:
            q.eq("steps", key, b, "release", b, terminal[k])
        delta[a]["extent", d] += peak - before
        delta[b]["extent", d] -= peak - after
        sizes[k], last[k], past[k] = after, b, n + emitted
        projected[b, k] += 1
    logged = Counter((r["time_ns"], r["dispatch_id"]) for r in rows["timeline"]
                     if r["event"] == "step")
    for t, k in sorted(projected.keys() | logged.keys()):
        q.eq("steps", k, t, "step count", logged[t, k], projected[t, k])
    for k, r in reserve.items():
        if k in terminal:
            delta[terminal[k]]["extent", r["d"]] -= sizes[k]


def _snapshots(rows, q, caps, limits, drain, delta, admits, paired):
    snapshots = q.index(rows["resources"], "resources", ("time_ns", "kind", "worker"), "time_ns")
    loans = q.index(rows.get("loans", ()), "loans", ("time_ns", "worker"), "time_ns")
    times = ({t for t, _, _ in snapshots} | {t for t, _ in loans} | set(delta) | {drain}
             | {r["time_ns"] for r in rows["timeline"]})
    for t, i in loans:
        q.eq("loans", i, t, "borrow enabled", True, i in limits)
    for t, kind, i in snapshots:
        q.eq("resources", (kind, i), t, "frame", True, (kind, i) in caps and 0 <= t <= drain)

    # Exact where all pinned owners are private. Prefix aliases are not in
    # resources.csv. In their presence verify physical bounds and leave exact
    # refcounts to PdEngine::audit_owners rather than adding aliases as pages.
    aliases = {}
    for r in rows["reservations"]:
        if r["active_hit_pages"]:
            aliases[r["d"]] = min(aliases.get(r["d"], drain), r["time_ns"])
    for r in rows["committed"]:
        if r["reused"]:
            aliases[r["d"]] = min(aliases.get(r["d"], drain), r["time_ns"])
    for r in rows["moves"]:
        for field in ("from_d", "to_d"):
            aliases[r[field]] = min(aliases.get(r[field], drain), r["time_ns"])
    state, debt = Counter(), Counter()
    peak, borrowed_ns, write_ns = 0, 0, 0
    since = 0
    spans = []
    for t in sorted(times):
        if t > since and any(debt.values()):
            spans.append((since, t, tuple(i for i in debt if debt[i])))
        borrowed_ns += (t - since) * sum(debt.values())
        write_ns += (t - since) * sum(state["write", i] for kind, i in caps if kind == "D")
        since = t
        state.update(delta[t])
        for (kind, i), cap in caps.items():
            key = kind, i
            r = snapshots.get((t, kind, i))
            if r is None:
                q.eq("resources", key, t, "present", True, False)
                continue
            if kind == "P":
                q.eq("resources", key, t, "outstanding", state["out", i], r["outstanding"])
                q.eq("resources", key, t, "used_p", state["used", i], r["used_p"])
                q.eq("resources", key, t, "capacity", True, 0 <= r["used_p"] <= cap)
                if t == drain:
                    q.eq("resources", key, t, "drained", (0, 0), (r["used_p"], r["outstanding"]))
                continue
            pin, idle, writing = r["pinned"], r["idle"], r["write_locked"]
            read, host = r["host_read_locked"], r["host_used"]
            q.eq("resources", key, t, "write_locked", state["write", i], writing)
            q.eq("resources", key, t, "host_read_locked", state["read", i], read)
            q.eq("resources", key, t, "nonnegative", True,
                 min(pin, idle, writing, read, host, state["extent", i]) >= 0 and read + writing <= host)
            if t < aliases.get(i, drain + 1):
                q.eq("resources", key, t, "pinned", state["extent", i], pin)
            else:
                q.eq("resources", key, t, "live owner", True,
                     (not state["extent", i] or pin > 0) and pin >= state["migration", i])
            owed = max(0, pin + idle + writing - cap)
            q.eq("resources", key, t, "loan limit", True, owed <= limits.get(i, 0))
            if paired:
                q.eq("resources", key, t, "physical pages", True,
                     state["used", i] + owed <= caps["P", i])
            record = loans.get((t, i))
            if record is not None:
                # settle_loans precedes the P admissions in schedule().
                before_launch = state["used", i] - admits[t, i]
                q.eq("loans", i, t, "before/after/P/pinned/idle/write",
                     (debt[i], owed, before_launch, pin, idle, writing),
                     tuple(record[f] for f in ("before", "after", "p_used", "pinned",
                                               "idle", "write_locked")))
                q.eq("loans", i, t, "change or discard", True, record["discarded"] >= 0 and
                     (debt[i] != owed or record["discarded"] > 0))
            elif owed != debt[i]:
                q.eq("loans", i, t, "transition", (debt[i], owed), None)
            debt[i] = owed
            peak = max(peak, owed)
            if t == drain:
                q.eq("resources", key, t, "drained", (0, 0, 0, 0), (pin, writing, read, owed))
    return dict(peak_loan=peak, loan_page_ns=borrowed_ns, write_page_ns=write_ns,
                shared_ref_workers=sorted(aliases)), spans


_TABLES = ("dispatches", "models", "requests", "cancelled", "commands", "restores", "reservations", "timeline",
           "allocation", "resources", "rounds", "grants", "staged", "steps", "committed", "moves")


def audit_rows(tables, cluster, links=None, *, borrow=(), pd_pages="whole", logical_page_bytes=None):
    """Consume each iterable once. No SDK, simulator, global cache or output files."""
    caps, limits = _config(cluster, borrow)
    names = list(_TABLES)
    if logical_page_bytes is not None:
        if "allocation" in tables or limits:
            raise ValueError("logical-only mode excludes an allocation table and borrowing")
        names.remove("allocation")
        names.append("flow_summary")
    if "race" in tables:
        names.append("race")
    if limits or "loans" in tables:
        names.append("loans")
    if links is not None:
        names.extend(("hops", "slices"))
        if "wire" in tables:
            names.append("wire")
        if "device_nodes" in tables:
            names.append("device_nodes")
    missing = set(names) - tables.keys()
    if missing:
        raise ValueError(f"full materialized tables required: {sorted(missing)}")
    rows = {name: list(_rows(tables[name])) for name in names}
    alloc = rows.get("allocation", [])
    if not rows["resources"] or (not alloc and logical_page_bytes is None):
        raise ValueError("need allocation and snapshots, select_output is unsupported")
    q = Checks()
    paired = bool(alloc and alloc[0]["stage"] == "PD")
    if limits and not paired:
        raise ValueError("borrow requires colocate")
    budget = caps
    if paired:
        if {i for k, i in caps if k == "P"} != {i for k, i in caps if k == "D"}:
            raise ValueError("colocated cluster requires equal pools")
        budget = {("PD", i): n + caps["D", i] for (k, i), n in caps.items() if k == "P"}
    if alloc:
        page, drain = alloc[0]["logical_page_bytes"], alloc[0]["allocated_ns"]
        q.eq("allocation", (), 0, "workers", sorted(budget), sorted((r["stage"], r["worker"]) for r in alloc))
    else:
        summary, = rows["flow_summary"]
        page, drain = logical_page_bytes, summary["drained_ns"]
        q.eq("flow_summary", (), drain, "dispatches", len(rows["dispatches"]), summary["dispatches"])
    if page <= 0 or drain < 0:
        raise ValueError("invalid page or drain")
    for r in alloc:
        key = r["stage"], r["worker"]
        q.eq("allocation", key, 0, "configured_pages", budget.get(key), r["configured_pages"])
        q.eq("allocation", key, 0, "usable", True, r["usable_pages"] >= r["configured_pages"])
        q.eq("allocation", key, 0, "page/drain/card_ns", (page, drain, r["ranks"] * drain),
             (r["logical_page_bytes"], r["allocated_ns"], r["card_ns"]))
    dispatch, terminal, reserve, commands, stop, delta, admits = _physical(rows, q, caps, drain)
    races = _outcomes(rows, q, dispatch, terminal, stop, drain)
    _host(rows, q, commands, stop)
    for serial, c in commands.items():
        q.eq("commands", serial, c["queued_ns"], "bytes", c["pages"] * page, c["bytes"])
    _steps(rows, q, dispatch, terminal, reserve, stop, delta)
    report, spans = _snapshots(rows, q, caps, limits, drain, delta, admits, paired)
    report.update(dispatches=len(dispatch), cancelled=len(stop), race_requests=races, dmas=len(commands),
                  drain_ns=drain, page_bytes=page, allocation_checked=bool(alloc), network=None)
    if links is not None:
        from link_accounting import account
        report["network"] = account(rows, q, commands, dispatch, page, drain, tuple(links), pd_pages, spans)
    q.finish()
    return report


def _csv(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


def audit(arm, cluster, topology=None, *, borrow=(), pd_pages="whole", logical_page_bytes=None):
    arm = Path(arm)
    if (arm / "suffix").is_dir() or arm.name == "suffix":
        raise ValueError("materialize the complete arm first")
    names = (*_TABLES, "wire", "device_nodes", "hops", "slices", "loans", "race", "flow_summary")
    tables = {n: _csv(arm / (n + ".csv")) for n in names if (arm / (n + ".csv")).is_file()}
    links = None
    if topology is not None:
        with Path(topology).open(encoding="utf-8-sig") as f:
            links = [tuple(map(int, next(f).split())) for _ in range(int(next(f)))]
    with Path(cluster).open(encoding="utf-8-sig") as f:
        return audit_rows(tables, f, links, borrow=borrow, pd_pages=pd_pages,
                          logical_page_bytes=logical_page_bytes)
