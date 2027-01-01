"""Compare split-pool live24 deployments, then rescore their receipts offline."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

SCHEMA = "ServeFold.choice24/1"


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(obj):
    return hashlib.sha256(json.dumps(obj, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def read_table(root, name):
    path = root / (name + ".csv")
    limit = csv.field_size_limit()
    try:
        if name in ("logical", "prefill"):
            csv.field_size_limit(max(limit, path.stat().st_size))
        with path.open(encoding="utf8", newline="") as f:
            return list(csv.DictReader(f))
    finally:
        csv.field_size_limit(limit)


def write(path, data):
    with path.open("x", encoding="utf8") as f:
        json.dump(data, f, separators=(",", ":"), allow_nan=False)
        f.write("\n")


def limits(cfg):
    return {r["id"]: [r.get("floor_ns", 0),
                       [[q["id"], q.get("lag_ns", 0)] for q in r.get("parents", [])]]
            for r in cfg["requests"]}


def timing(graph, people):
    """Reapply the original constraints to this arm's own terminal timestamps."""
    check(people.keys() == graph.keys(), "graph and receipt have different people")
    early = late = exact = 0
    changes = {}
    for name, (floor, parents) in graph.items():
        arrival = people[name]["arrival"]
        if not parents:
            check(arrival == floor, f"{name}: exogenous release changed")
            continue
        check(all(people[p]["result"] == "success" for p, _ in parents),
              "timing comparison requires all parent completions")
        bounds = [(floor, None)] + [(people[p]["end"] + lag, p) for p, lag in parents]
        bound = max(t for t, _ in bounds)
        dt = arrival-bound
        if dt:
            changes[name] = dict(delta_ns=dt, bound_ns=bound,
                                 binding=[p for t,p in bounds if t == bound])
        early += int(dt < 0)
        late += int(dt > 0)
        exact += int(dt == 0)
    kind = "early" if early else "late_only" if late else "exact"
    return dict(kind=kind, early=early, exact=exact, late=late, changes=changes)


def collect(folder, cfg):
    """Keep just the causal path per request, plus the native version and totals."""
    summary = json.loads((folder / "summary.json").read_bytes())
    receipt = json.loads((folder / "receipt24.json").read_bytes())
    check(receipt["files"]["config.json"] == summary["config_sha256"] and
          receipt["version"] == summary["version"], "inconsistent live24 receipt")
    logical = read_table(folder, "logical")
    dispatch = {int(row["dispatch_id"]): row for row in read_table(folder, "dispatch")}
    by_request = cfg.get("observability") == "requests"
    if by_request:
        check(summary["observability"]=="requests", "unexpected observation mode")
        index = {int(x["dispatch_id"]): x for x in read_table(folder, "attempts")}
        unlock = {j:int(x["unlock_ns"]) for j,x in index.items()}
        hits = {j:max(0,int(x["hit_pages"])) for j,x in index.items()}
        prefill = index
    else:
        index = {int(row["id"]): row for row in read_table(folder, "requests")}
        unlock = {int(x["id"]): int(x["time_ns"]) for x in read_table(folder, "events")
                  if x["event"] == "unlock"}
        hits = {int(x["id"]): int(x["hit_pages"]) for x in read_table(folder, "reservations")}
        prefill = {int(x["dispatch_id"]): x for x in read_table(folder, "prefill")} if cfg.get("prefill_cache") else {}
    check([r["id"] for r in logical] == [r["id"] for r in cfg["requests"]], "logical identity drift")
    people = {}
    for seq, (request, row) in enumerate(zip(cfg["requests"], logical)):
        j = int(row["dispatch_id"])
        name = row["id"]
        arrival = int(row["arrival_ns"])
        r = dict(result=row["result"], arrival=arrival, end=int(row["end_ns"]), first=int(row["first_ns"]),
                 p=int(row["p"]), d=int(row["d"]), dispatch=j)
        if r["result"] == "success":
            m = index[j]
            if by_request:
                check(int(m["id"]) == seq and int(m["attempt"]) == 0 and
                      int(m["p"]) == r["p"] and int(m["d"]) == r["d"] and
                      int(m["first_ns"]) == r["first"], f"{name}: attempt mismatch")
            check(r["end"] == int(m["finish_ns"]) and arrival == int(m["arrival_ns"]) and
                  arrival <= r["first"] <= r["end"], f"{name}: inconsistent physical timing")
            r.update(admit=int(m["admit_ns"]), reserve=int(m["reserve_ns"]), ready=int(m["ready_ns"]),
                     decode=int(m["decode_ns"]), unlock=unlock[j], hit_pages=hits.get(j, 0),
                     proposed=int(dispatch[j]["proposed_p"]))
            if cfg.get("prefill_cache"):
                r.update(p_hit_pages=int(prefill[j]["reused_pages"]),
                         computed_tokens=int(prefill[j]["p_tokens" if by_request else "computed_tokens"]))
                for field in ("affinity_pages", "resident_pages", "batch_pages", "pd_pages"):
                    if field in prefill[j]:
                        r[field] = int(prefill[j][field])
                    elif field in dispatch[j]:
                        r[field] = int(dispatch[j][field])
            bounds = [(request.get("floor_ns", 0), None)]
            for edge in request.get("parents", ()):
                parent = edge["id"]
                bounds.append((people[parent]["end"] + edge.get("lag_ns", 0), parent))
            check(max(t for t, _ in bounds) == arrival, f"{name}: release mismatch")
            r["binding"] = [q for t, q in bounds if t == arrival]
        people[name] = r
    return dict(version=summary["version"], config_sha256=summary["config_sha256"],
                build={k:receipt[k] for k in ("source","native","frontend")},
                files=receipt["files"],
                prefill={k:summary[k] for k in ("prefill_tokens","prefill_reused_pages","prefill_evicted_pages","prefill_batch_pages")
                         if k in summary},
                drain_ns=summary["drain_ns"], dma_bytes=summary["dma_bytes"],
                hit_pages=summary["hit_pages"], people=people)


def actions(workers, protocol):
    if workers == 1:
        return ["least"]
    return ["least", "prefix", "move"] + (["resident"] if protocol.get("include_resident") else [])


def capture(args):
    cfg = json.loads(args.config.read_text(encoding="utf-8-sig"))
    check(cfg["schema"] == "ServeFold.live24/1" and cfg.get("deployment", "split") == "split"
          and not cfg.get("compare") and "override" not in cfg,
          "use a split live24 base without compare or override")
    check(all(set(r) <= {"id", "p", "d", "keys", "parents", "floor_ns"} for r in cfg["requests"]),
          "this study requires one model attempt and no tools or cancels")
    check(cfg["requests"] and cfg["p"] and cfg["d"] and
          cfg["slo"]["ttft_ns"] > 0 and cfg["slo"]["e2e_ns"] > 0,
          "expected nonempty workload, P, D and positive slo limits")
    check(cfg.get("route", "least") == "least", "use least as the common reference")
    check(not args.out.exists(), "use a new output path")
    p, d = cfg["p"], cfg["d"]
    sizes = [(a, b) for a in range(1, min(2, len(p))+1) for b in range(1, min(2, len(d))+1)]
    if args.only:
        sizes = [(len(p), len(d))]
    elif args.size:
        sizes = [tuple(item) for item in args.size]
        check(len(set(sizes)) == len(sizes) and all(0 < a <= len(p) and 0 < b <= len(d)
              for a, b in sizes), "specify distinct positive pool sizes within the base deployment")
    target = cfg["requests"][0]["id"] if args.target is None else args.target
    check(any(r["id"] == target for r in cfg["requests"]), "unknown --target")
    protocol = {k: v for k, v in cfg.items() if k not in ("source", "requests", "slo")}
    protocol.update(sizes=sizes, target=args.target)
    if args.resident:
        check(cfg.get("prefill_cache") and any(a>1 for a,_ in sizes),
              "--resident requires prefill_cache=true and a multi-P candidate")
        protocol["include_resident"] = True
    anchor = tuple(args.freeze_from) if args.freeze_from else None
    if anchor:
        check(anchor in sizes, "--freeze-from must be one of the selected pool sizes")
        protocol["freeze_from"] = anchor
    record = dict(schema=SCHEMA, input_sha256=digest(cfg), source=cfg.get("source", ""),
                  protocol=protocol, slo=cfg["slo"], target=target, graph=limits(cfg), arms=[])
    baseline = None
    for a, b in sorted(sizes, key=lambda size: size != anchor):
        original = dict(cfg, p=p[:a], d=d[:b])
        if not anchor:
            baseline = None
        for action in actions(a, protocol):
            test = dict(original, route="least" if action == "move" else action)
            if action == "move":
                test["override"] = dict(id=target, attempt=0, p=1)
            for clock in ("live", "frozen"):
                plan = test
                if clock == "frozen":
                    # Preserve config row order, changing only release constraints.
                    rows = []
                    for r in test["requests"]:
                        t = baseline[r["id"]]["arrival"]
                        check(t >= 0, "reference contains unreleased work, cannot freeze")
                        rows.append(dict(r, parents=[], floor_ns=t))
                    plan = dict(test, requests=rows)
                name = f"{a}P{b}D-{action}"
                with tempfile.TemporaryDirectory(prefix="choice24-") as temp:
                    spec, result = Path(temp)/"in.json", Path(temp)/"result"
                    write(spec, plan)
                    subprocess.run([str(args.cli.resolve()), "live24", "--config", str(spec),
                                    "--out", str(result)], check=True, stdout=subprocess.DEVNULL)
                    arm = collect(result, plan)
                arm.update(name=name, clock=clock, p=a, d=b, action=action)
                if baseline is None:
                    baseline = arm["people"]
                if action == "least" and clock == "frozen" and (not anchor or anchor == (a, b)):
                    for k, r in baseline.items():
                        check({x:v for x,v in r.items() if x!="binding"} ==
                              {x:v for x,v in arm["people"][k].items() if x!="binding"},
                              f"{name}: frozen baseline diverged at {k}")
                record["arms"].append(arm)
    # Execution starts at the anchor. Selection ties use the user's original order.
    order = {size:i for i,size in enumerate(sizes)}
    record["arms"].sort(key=lambda arm: order[arm["p"], arm["d"]])
    versions = {a["version"] for a in record["arms"]}
    check(len(versions) == 1 and len({digest(a["build"]) for a in record["arms"]}) == 1,
          "mixed live24 versions")
    record["build"] = record["arms"][0]["build"]
    record["version"] = versions.pop()
    write(args.out, record)
    return dict(arms=len(record["arms"]), version=record["version"], target=target)


def percentile(values, n):
    return sorted(values)[(n*len(values)+99)//100-1]


def score(arm, first, last, percent):
    people = arm["people"]
    need = (percent*len(people)+99)//100
    ttft, e2e, passed, cut = [], [], set(), []
    for k, r in people.items():
        if r["result"] != "success":
            continue
        t, f = r["first"]-r["arrival"], r["end"]-r["arrival"]
        if t <= first and f <= last:
            passed.add(k)
        ttft.append(t)
        e2e.append(f)
        cut.append(max(t, (f*first+last-1)//last))
    complete = len(cut) == len(people)
    n = arm["p"] + arm["d"]
    return dict(name=arm["name"], clock=arm["clock"], resources=n, passed=len(passed), need=need,
                failures=len(people)-len(cut), n=len(people), eligible=complete and len(passed)>=need,
                misses=[k for k in people if k not in passed],
                joint_first_ns=sorted(cut)[need-1] if complete else None,
                ttft95_ns=percentile(ttft,95) if complete else None,
                ttft99_ns=percentile(ttft,99) if complete else None,
                e2e95_ns=percentile(e2e,95) if complete else None,
                e2e99_ns=percentile(e2e,99) if complete else None,
                drain_ns=arm["drain_ns"], resource_ns=n*arm["drain_ns"],
                dma_bytes=arm["dma_bytes"], hit_pages=arm["hit_pages"], **arm.get("prefill", {}))


def choose(rows, bound=None):
    valid = [r for r in rows if (r["eligible"] if bound is None else
             r["joint_first_ns"] is not None and r["joint_first_ns"] <= bound)]
    if not valid:
        return None
    return min(valid, key=lambda r:(r["resources"], r["resource_ns"], r["e2e95_ns"]))["name"]


def assess(chosen, live, best):
    if chosen is None:
        return "abstained" if best else "no_solution"
    if not live[chosen]["eligible"]:
        return "infeasible"
    if chosen == best:
        return "best"
    return "excess" if live[chosen]["resources"] > live[best]["resources"] else "same_size"


def compare(a, b, sa, sb):
    ka, kb = set(sa["misses"]), set(sb["misses"])
    changes = {}
    for field in ("p", "d", "first", "end", "arrival", "unlock", "hit_pages"):
        diff = [k for k,r in a.items() if r.get(field) != b[k].get(field)]
        if diff:
            changes[field] = min(diff, key=lambda k: min(a[k]["arrival"], b[k]["arrival"]))
    return dict(gained=sorted(ka-kb), lost=sorted(kb-ka), first_changed_by_arrival=changes,
                moved_arrivals=sum(a[k]["arrival"] != b[k]["arrival"] for k in a),
                drain_delta_ns=sb["drain_ns"]-sa["drain_ns"],
                dma_delta_bytes=sb["dma_bytes"]-sa["dma_bytes"])


def bound(args):
    """Ignore all contention. Even this optimistic first token can miss the joint goal."""
    cfg = json.loads(args.config.read_text(encoding="utf-8-sig"))
    check(cfg["schema"] == "ServeFold.live24/1" and cfg.get("first_token", "P") == "P"
          and "pricing" not in cfg and "p_prices_ns" not in cfg
          and not cfg.get("prefill_coalesce") and cfg.get("deployment", "split") == "split",
          "bound requires fixed-price split, first_token=P and no prefill coalescing")
    limit = min(cfg["slo"]["ttft_ns"], cfg["slo"]["e2e_ns"])
    cached = cfg.get("prefill_cache", False)
    check(type(cached) is bool and cfg["p"] and cfg["requests"] and
          1 <= args.percent <= 100 and limit > 0, "expected nonempty pools and jobs, positive SLO, 1..100%")
    prices = []
    for worker in cfg["p"]:
        _, _, launch, token, budget, chunk = worker
        check(all(type(x) == int for x in worker) and min(launch, token) >= 0 and
              launch+token > 0 and min(budget,chunk) > 0, "invalid P price")
        prices.append((launch, token, min(budget,chunk)))

    def earliest(n):
        return min(launch*((n+width-1)//width) + token*n for launch,token,width in prices)

    misses = []
    for r in cfg["requests"]:
        n = r["p"]
        check(type(n) == int and n > 0, "invalid prompt")
        hit = min(len(r.get("keys", ())) * cfg.get("key_pages", 1), (n-1)//16) if cached else 0
        optimistic = earliest(n-16*hit)
        if optimistic > limit:
            misses.append(dict(id=r["id"], prompt=n, min_work=n-16*hit, earliest_ns=optimistic))
    count = len(cfg["requests"])
    need = (count*args.percent+99)//100
    ceiling = count-len(misses)
    result = dict(input_sha256=digest(cfg), limit_ns=limit, prefill_cache=cached,
                  count=count, need=need, max_passed=ceiling, unavoidable=misses,
                  status="excluded" if ceiling<need else "open")
    write(args.out, result)
    return {k:v for k,v in result.items() if k not in ("input_sha256","unavoidable")}


def select_all(report):
    """Every window must qualify. Compare total resource time, then worst tail."""
    feasible = {}
    for name in report[0]["candidates"]:
        cells = [item["candidates"][name]["live"] for item in report]
        if all(cell["eligible"] for cell in cells):
            feasible[name] = (cells[0]["resources"], sum(c["resource_ns"] for c in cells),
                              max(c["e2e95_ns"] for c in cells))
    return min(feasible, key=feasible.get, default=None)


def analyze(args):
    report = []
    prior = None
    lock = None
    check(not args.out.exists(), "use a new output path")
    if args.save_lock:
        check(not args.save_lock.exists() and args.save_lock.resolve() != args.out.resolve(),
              "use a separate new lock path")
    if args.use_lock:
        lock = json.loads(args.use_lock.read_bytes())
        check(lock["schema"] == "ServeFold.choice24.lock/1", "unknown decision lock")
    if args.configs:
        check(len(args.configs) == len(args.records), "supply one original config per record")
    for i, path in enumerate(args.records):
        rec = json.loads(path.read_bytes())
        check(rec["schema"] == SCHEMA, "unknown receipt")
        first, last = args.slo or (rec["slo"]["ttft_ns"], rec["slo"]["e2e_ns"])
        check(first > 0 and last > 0 and 1 <= args.percent <= 100, "require positive limits and 1..100%")
        if args.configs:
            cfg = json.loads(args.configs[i].read_bytes())
            check(digest(cfg) == rec["input_sha256"], "input does not match capture")
            graph = limits(cfg)
        else:
            check("graph" in rec, "legacy receipt requires --configs")
            graph = rec["graph"]
        scores, raw = {"live":{}, "frozen":{}}, {}
        for arm in rec["arms"]:
            key = arm["clock"], arm["name"]
            check(key not in raw and arm["version"] == rec["version"], "duplicate or mixed version")
            raw[key] = arm["people"]
            scores[key[0]][key[1]] = score(arm, first, last, args.percent)
        live, frozen = scores["live"], scores["frozen"]
        expected = [f"{a}P{b}D-{act}" for a, b in rec["protocol"]["sizes"]
                    for act in actions(a, rec["protocol"])]
        check(list(live) == list(frozen) == expected, "incomplete or reordered candidate grid")
        current = digest([rec["protocol"], rec["version"], rec.get("build"),
                          first, last, args.percent, list(live)])
        if prior is not None:
            check(prior == current, "migration requires the same deployment grid, limits, action rule and build")
        prior = current
        best, fixed = choose(live.values()), choose(frozen.values())
        table = {}
        intervals = []
        # Only eligibility can change at these exact integer breakpoints.
        points = {1}
        points.update(r["joint_first_ns"] for r in [*live.values(), *frozen.values()]
                      if r["joint_first_ns"] is not None)
        for t in sorted(points):
            actual = choose(live.values(), t)
            guess = choose(frozen.values(), t)
            if intervals and (actual, guess) == (intervals[-1]["live"], intervals[-1]["frozen"]):
                continue
            intervals.append(dict(from_ttft_ns=t, live=actual, frozen=guess))
        anchor = rec["protocol"].get("freeze_from")
        for name in live:
            base = name.split("-")[0]+"-least"
            check(timing(graph, raw["live",name])["kind"] == "exact", "closed-loop release mismatch")
            reference = f"{anchor[0]}P{anchor[1]}D-least" if anchor else base
            check(all(person["arrival"] == raw["live",reference][k]["arrival"]
                      for k,person in raw["frozen",name].items()), "frozen reference drift")
            table[name] = dict(live=live[name], frozen=frozen[name],
                release=timing(graph, raw["frozen",name]),
                vs_least=compare(raw["live", base], raw["live", name], live[base], live[name]),
                frozen_vs_live=compare(raw["live", name], raw["frozen", name], live[name], frozen[name]))
        late = {k for k,v in table.items() if v["release"]["kind"] == "late_only"}
        only_late = choose([frozen[k] if k in late else live[k] for k in live])
        corrected = choose([live[k] if k in late else frozen[k] for k in live])
        item = dict(source=rec["source"], late_only_prediction=only_late, late_corrected=corrected, input_sha256=rec["input_sha256"], version=rec["version"],
                    ttft_ns=first, e2e_ns=last, percent=args.percent, live=best, frozen=fixed,
                    frozen_result=assess(fixed, live, best), frontier=intervals, candidates=table)
        if lock:
            check(current == lock["protocol_sha256"], "incompatible grid, build, action rule or SLO")
            check(rec["input_sha256"] not in lock["inputs"], "same input as a selection window")
            name = lock["choice"]
            check(name is None or name in live, "locked action absent from grid")
            item.update(locked_choice=name, locked_result=assess(name, live, best))
        if report:
            previous = report[-1]["live"]
            item.update(previous_choice=previous, previous_result=assess(previous, live, best))
        report.append(item)
    if args.save_lock:
        inputs = [r["input_sha256"] for r in report]
        check(len(set(inputs)) == len(inputs), "duplicate selection window")
        write(args.save_lock, dict(schema="ServeFold.choice24.lock/1", protocol_sha256=prior,
                                   inputs=inputs, choice=select_all(report)))
    write(args.out, report)
    return [{k:v for k,v in r.items() if k in ("live","frozen","previous_choice","previous_result",
                                                 "frozen_result","locked_choice","locked_result")}
            for r in report]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    cmds = ap.add_subparsers(dest="command", required=True)
    low = cmds.add_parser("bound", help="exclude impossible first-token goals without replay")
    low.add_argument("config", type=Path)
    low.add_argument("--out", required=True, type=Path)
    low.add_argument("--percent", default=95, type=int)
    cap = cmds.add_parser("capture", help="run the installed CLI once per cell, keep compact receipts")
    cap.add_argument("config", type=Path)
    cap.add_argument("out", type=Path)
    cap.add_argument("--cli", type=Path, required=True)
    grid = cap.add_mutually_exclusive_group()
    grid.add_argument("--only", action="store_true", help="keep just the base deployment")
    grid.add_argument("--size", nargs=2, type=int, action="append", metavar=("P", "D"),
                      help="use a prefix of each base pool, repeat in tie order")
    cap.add_argument("--resident", action="store_true",
                     help="add the visible P residency policy to multi-P cells with prefill_cache=true")
    cap.add_argument("--freeze-from", type=int, nargs=2, metavar=("P", "D"),
                     help="reuse the live least arrivals from one selected deployment for the whole grid")
    cap.add_argument("--target", help="move this row to P1 once, default first row")
    ana = cmds.add_parser("analyze", help="rescore compatible windows in the given order, no simulation")
    ana.add_argument("records", type=Path, nargs="+")
    ana.add_argument("--configs", nargs="+", type=Path, help="original configs for legacy receipts")
    lock = ana.add_mutually_exclusive_group()
    lock.add_argument("--save-lock", type=Path, help="select one live decision passing every window")
    lock.add_argument("--use-lock", type=Path, help="evaluate an existing decision on different inputs")
    ana.add_argument("--out", type=Path, required=True)
    ana.add_argument("--slo", nargs=2, type=int, metavar=("TTFT_NS", "E2E_NS"))
    ana.add_argument("--percent", default=95, type=int)
    args = ap.parse_args()
    try:
        run = {"bound":bound, "capture":capture, "analyze":analyze}
        print(json.dumps(run[args.command](args)))
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
