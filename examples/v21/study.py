"""Run a local ServeFold V21 PD study, save portable inputs and inspect paired outcomes."""
import argparse
from bisect import bisect_right
from contextlib import contextmanager
from contextvars import ContextVar
import csv
import hashlib
from itertools import zip_longest
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
FILES = ("templates", "cluster", "jobs", "rules", "steps", "memory", "windows", "wire_routes")
FLAGS = {"chain_history":"--chain-history", "share_prefix":"--share-prefix", "keep_steps":"--keep-steps", "step_stats":"--step-stats",
         "first_dispatch_id":"--first-dispatch-id",
         "no_feedback_stats":"--no-feedback-stats",
         "recheck_writes":"--recheck-writes", "retry_stats":"--retry-stats",
         "select_output":"--select-output", "share_links": "--share-links", "audit": "--audit-owners", "colocate": "--colocate", "redirect": "--redirect-on-drain",
         "single_proposal": "--single-proposal", "idle": "--cache-idle"}
MODES = {"step": [], "feedback": ["--feedback-pd"], "fold": ["--fold-pd"], "merge": ["--merge-pd"]}
DEFAULT = dict(host_pages=2, page_bytes=1048576, topology="shared", selector="scan", execution="step")
FLAGS["audit_g05"] = "--audit-g05"
KEYS = set(FILES) | set(FLAGS) | set(DEFAULT) | {
    "clock", "target", "attempt", "branch", "draft_ns", "cancel", "cache", "jitter", "online", "borrow", "pd_pages"
}


def digest(file):
    h = hashlib.sha256()
    with file.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def part_file(path,name):
    branch=path/'suffix'
    return (branch if branch.is_dir() else path)/(name+'.csv')


_prefix_index = ContextVar("verified_prefix_index",default=None)


@contextmanager
def _read_prefixes():
    """Use only between full inventory checks of the same read-only snapshot."""
    scope = _prefix_index.set({})
    try:
        yield
    finally:
        _prefix_index.reset(scope)


def prefix_parts(arm):
    index = _prefix_index.get()
    if index is None:
        return _load_parts(arm)
    if arm not in index:
        index[arm] = _load_parts(arm)
    return index[arm]


def _load_parts(arm):
    """A single flush boundary. cut.txt was independently emitted by the resumed arm."""
    if not (arm/'suffix').is_dir():
        raise ValueError('expected changed arm with shared prefix')
    with (arm.parent/'prefix.csv').open(encoding='utf-8',newline='') as src:
        parts={r['file']:int(r['bytes']) for r in csv.DictReader(src) if r['file']!='cut.txt'}
    if any(Path(name).name != name or n<0 for name,n in parts.items()):
        raise ValueError('invalid prefix index')
    if parts.keys()-{f.name for f in (arm/'suffix').iterdir()}:
        raise ValueError('missing suffix file')
    return parts


def prefix_blocks(arm,name,n,lines=False):
    if not n:
        return
    with (arm.parent/'base'/name).open('rb') as src:
        while n:
            block=src.readline(n) if lines else src.read(min(65536,n))
            if not block or (lines and not block.endswith(b'\n')):
                raise ValueError('short or unflushed fork prefix: '+name)
            n-=len(block)
            yield block


def rows(path,name):
    file=part_file(path,name)
    if file.parent==path:
        if file.is_file():
            with file.open(encoding='utf-8',newline='') as src:
                yield from csv.DictReader(src)
        return
    n=prefix_parts(path).get(file.name,0)
    if file.is_file():
        def lines():
            for line in prefix_blocks(path,file.name,n,True):
                yield line.decode('utf-8')
            with file.open(encoding='utf-8',newline='') as src:
                yield from src
        yield from csv.DictReader(lines())


def materialize(args):
    parts=prefix_parts(args.arm)
    args.out.mkdir()
    for tail in (args.arm/'suffix').iterdir():
        with (args.out/tail.name).open('xb') as dst,tail.open('rb') as src:
            if n:=parts.get(tail.name):
                for block in prefix_blocks(args.arm,tail.name,n):
                    dst.write(block)
            shutil.copyfileobj(src,dst,65536)


def write_rows(file, data):
    with file.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)


BINARY = ROOT / "bin" / ("servefold-v21.exe" if os.name == "nt" else "servefold-v21")


def expand(spec):
    """Exhaustive Cartesian product. Never prune a deployment by capacity."""
    from itertools import product
    if set(spec) - {"common","runs","matrix","budget","rates","provenance"}:
        raise ValueError("unknown study fields")
    if ("runs" in spec) == ("matrix" in spec):
        raise ValueError("provide exactly one of runs and matrix")
    if "runs" in spec:
        if not spec["runs"]:
            raise ValueError("no study runs")
        return spec["runs"]
    axes = spec["matrix"]
    if not axes or not all(axes.values()):
        raise ValueError("empty matrix axis")
    cases = {}
    for variant in product(*(axis.items() for axis in axes.values())):
        name = "__".join(label for label,_ in variant)
        if name in cases:
            raise ValueError(f"ambiguous matrix label {name}")
        patch = {}
        for _, override in variant:
            conflict = patch.keys() & override.keys()
            if conflict:
                raise ValueError(f"axes both set {sorted(conflict)}")
            patch.update(override)
        cases[name] = patch
    return cases


def validate(name, c):
    missing = [k for k in ("templates", "jobs", "rules", "cluster") if not c.get(k)]
    if missing:
        raise ValueError(f"{name}: missing {', '.join(missing)}")
    if c["execution"] not in MODES:
        raise ValueError(f"{name}: unknown execution mode {c['execution']}")
    if c.get("target") is not None and (not isinstance(c["target"],list) or len(c["target"]) != 2 or
                                        any(type(x) is not int or x < 0 for x in c["target"])):
        raise ValueError(f"{name}: target expects nonnegative [id, P]")
    if c.get("branch") and (c["branch"] not in ("fork","replay") or c.get("target") is None):
        raise ValueError(f"{name}: branch needs fork or replay and a target [id, P]")
    if c.get("share_prefix") and c.get("branch") != "fork":
        raise ValueError(f"{name}: share_prefix requires branch=fork")
    if c.get("borrow") and not c.get("colocate"):
        raise ValueError(f"{name}: borrow requires colocate")
    if "pd_pages" in c and (c["pd_pages"] not in ("fifo","long") or not c.get("share_links")):
        raise ValueError(f"{name}: pd_pages needs fifo or long with share_links")
    if (c.get("share_links") or c.get("wire_routes")) and not c["topology"].startswith("paths:"):
        raise ValueError(f"{name}: link policies require topology paths:FILE")
    if "online" in c and (not isinstance(c["online"],list) or len(c["online"]) != 3 or not isinstance(c["online"][0], str)):
        raise ValueError(f"{name}: online expects [policy, period_ns, delay_ns]")
    for key in FLAGS:
        if key in c and type(c[key]) is not bool:
            raise ValueError(f"{name}: {key} must be true or false")


def freeze(spec, directory, dest):
    plans = expand(spec)
    if len({label.casefold() for label in plans}) != len(plans):
        raise ValueError("case-insensitive run label collision")
    bundle = dest / "inputs"
    bundle.mkdir()
    sources = {}

    def asset(name):
        path = (directory / name).resolve(strict=True)
        if path not in sources:
            key = digest(path)
            # Native parsers select binary KVT and KV5 inputs by extension.
            target = bundle / (key + path.suffix)
            if not target.exists():
                shutil.copyfile(path, target)
                if digest(target) != key:
                    raise ValueError(f"input changed during snapshot {path}")
            sources[path] = target.relative_to(dest).as_posix()
        return sources[path]

    def fleet(name):
        path = (directory / name).resolve(strict=True)
        lines = []
        for line in path.read_text(encoding="utf-8").splitlines():
            words = line.split()
            if not words:
                continue
            kind, sep, price = words[-1].partition(":")
            if sep:
                words[-1] = kind + ":" + Path(asset(path.parent / price)).name
            lines.append(" ".join(words))
        payload = ("\n".join(lines) + "\n").encode()
        target = bundle / (hashlib.sha256(payload).hexdigest() + ".fleet")
        target.write_bytes(payload)
        return target.relative_to(dest).as_posix()

    cases = {}
    for name, patch in plans.items():
        if not re.fullmatch("[a-zA-Z0-9_-]+", name):
            raise ValueError(f"invalid run label {name}")
        c = {**DEFAULT, **spec.get("common", {}), **patch}
        from capabilities import validate_profile
        validate_profile(name,c,spec.get("provenance",{}))
        if set(c) - KEYS:
            raise ValueError(f"unknown fields {sorted(set(c)-KEYS)}")
        validate(name, c)
        if c.get("first_dispatch_id") and not c["online"][0].startswith("so21:"):
            raise ValueError(f"{name}: first_dispatch_id requires an online so21: plugin")
        for k in FILES:
            if c.get(k):
                c[k] = asset(c[k])
        for k in ("topology", "clock"):
            kind, sep, path = c.get(k, "").partition(":")
            if sep:
                c[k] = kind + ":" + (fleet(path) if kind == "fleet" else asset(path))
        if "online" in c and c["online"][0].startswith(("so:", "so21:")):
            kind, path = c["online"][0].split(":", 1)
            c["online"] = [kind + ":" + asset(path), *c["online"][1:]]
        cases[name] = c
    budget = spec.get("budget", {})
    rates = spec.get("rates")
    if set(budget) - {"cards", "pages", "cost_nano"}:
        raise ValueError("budget supports cards, pages and cost_nano")
    if "cost_nano" in budget and rates is None:
        raise ValueError("cost_nano needs explicit rates")
    if any(type(v) is not int or v < 0 for v in budget.values()):
        raise ValueError("budgets must be nonnegative integers")
    if rates is not None and (set(rates) != set(cases) or any(not isinstance(r,dict) for r in rates.values())):
        raise ValueError("provide worker rates for every expanded run label")
    provenance = {name:asset(path) for name,path in spec.get("provenance",{}).items()}
    if "source" in provenance and "observed" in provenance:
        from research_api import check_import
        check_import(dest,cases,provenance)
    if "agent" in provenance:
        from capabilities import check_agent
        check_agent(dest,cases,provenance)
    dump(dest / "study.json", dict(runs=cases, budget=budget, rates=rates, provenance=provenance))
    dump(dest / "original.json", spec)
    return cases, budget, rates


def command(c):
    args = ["--pd20", c["templates"], c["cluster"], c["host_pages"], c["page_bytes"],
            c["topology"], c["selector"]]
    if c.get("target") is not None:
        args.extend(c["target"])
        args.extend(["--attempt", c.get("attempt", 0)])
    elif c.get("attempt") is not None:
        raise ValueError("attempt needs target")
    if c.get("branch"):
        args.append({"fork": "--fork", "replay": "--branch"}[c["branch"]])
    args.extend(["--pd-flow", c["jobs"], c["rules"], *MODES[c["execution"]]])
    for k, flag in (("steps", "--pd-steps"), ("memory", "--memory"), ("windows", "--windows"),
                    ("wire_routes", "--wire-routes"), ("clock", "--clock"), ("draft_ns", "--draft-token-ns")):
        if c.get(k) is not None:
            args.extend([flag, c[k]])
    if "pd_pages" in c:
        args.extend(["--pd-pages", c["pd_pages"]])
    for k, flag in (("online", "--online20"), ("jitter", "--tool-jitter"), ("cache", "--cache")):
        if c.get(k) is not None:
            args.extend([flag, *c[k]])
    for cancel in c.get("cancel", []):
        args.extend(["--cancel", *cancel])
    for policy in c.get("borrow", []):
        args.extend(["--borrow", *policy])
    args.extend(flag for k, flag in FLAGS.items() if c.get(k))
    return list(map(str, args))


def summarize(name, path, result, budget, rates, ledger):
    flow, = rows(path, "flow_summary")
    if part_file(path,"selection").exists():
        selected, = rows(path, "selection")
        peak = int(selected["peak_pinned_one_d"])
    else:
        peak = max((int(r["pinned"]) for r in rows(path, "resources") if r["kind"]=="D"), default=0)
    alloc = list(rows(path, "allocation"))
    if budget and not alloc:
        raise ValueError("budget comparison requires memory for each deployment")
    cards = sum(int(r["ranks"]) for r in alloc)
    pages = sum(int(r["configured_pages"]) for r in alloc)
    charge = 0
    if rates is not None:
        if not alloc or set(rates) != {r["stage"] + r["worker"] for r in alloc}:
            raise ValueError(f"{name} needs one rate per allocated worker")
        for r in alloc:
            worker = r["stage"] + r["worker"]
            rate = rates[worker]
            if type(rate) is not int or rate < 0:
                raise ValueError(f"{name} {worker} rate must be a nonnegative integer per rank-second")
            cost = rate * int(r["card_ns"])
            ledger.append(dict(run=name, worker=worker, ranks=r["ranks"], card_ns=r["card_ns"],
                               rate=rate, cost_nano=cost))
            charge += cost
    slo = list(rows(path, "slo"))
    failed = sum(r["result"] != "success" for r in rows(path, "nodes"))
    def total(table, col):
        return sum(int(r[col]) for r in rows(path, table))
    if part_file(path,"slices").is_file():
        # Shared senders on one link report the same service interval.
        seen = set()
        busy = 0
        for r in rows(path, "slices"):
            key = r["link"], r["start_ns"], r["end_ns"]
            if key not in seen:
                seen.add(key)
                busy += int(r["end_ns"]) - int(r["start_ns"])
    else:
        busy = sum(int(r["end_ns"]) - int(r["start_ns"]) for r in rows(path, "hops"))
    fits = (cards <= budget.get("cards", cards) and pages <= budget.get("pages", pages)
            and charge <= budget.get("cost_nano", charge))
    return dict(run=name, fits=int(fits), cost_nano=charge if rates is not None else "",
                cards=cards if alloc else "", pages=pages if alloc else "",
                card_ns=total("allocation", "card_ns") if alloc else "",
                nodes=flow["nodes"], unsuccessful=failed, attempts=flow["dispatches"],
                objectives=len(slo), joint_ok=sum(int(r["joint_ok"]) for r in slo),
                flow_end_ns=flow["flow_end_ns"], drained_ns=result["drained_ns"],
                p90_ttft_ns=result["p90_ttft_ns"], p90_e2e_ns=result["p90_e2e_ns"],
                verified=total("generation", "verified"), returned=total("generation", "returned"),
                drafted=total("generation", "drafted"), draft_ns=total("verification", "draft_ns"),
                batch_ns=total("rounds", "ns") if part_file(path,"rounds").exists() else "",
                dma_bytes=total("commands", "bytes"), device_bytes=total("wire", "bytes"),
                moved_pages=sum(int(r["pages"]) for r in rows(path,"moves") if r["state"] in ("copied","moved")),
                migrated_hits=total("migration_hits","pages"), cache_hits=total("reservations","hit_pages"),
                redirects=sum(r["event"] == "redirect" for r in rows(path,"timeline")),
                samples=sum(1 for _ in rows(path,"samples")), effective=total("samples","effective"),
                hop_service_ns=busy if any(rows(path, "hops")) else "",
                peak_loan=max((int(r["after"]) for r in rows(path, "loans")), default=0),
                peak_pinned_one_d=peak,
                fast_retired=total("feedback_stats", "accepted") - total("progress_stats", "quiet"))


def _first_record(base,case,table,common):
    """Compare native unquoted records directly. Fall back to logical CSV for other layouts."""
    left,right = part_file(base,table),part_file(case,table)
    if left.parent==base and (right.parent==case or common is not None):
        if left.is_file() and right.is_file():
            with left.open("rb") as a, right.open("rb") as b:
                skip = common.get(left.name,0) if common else 0
                found = _native_difference(a,b,skip)
                if found is not NotImplemented:
                    return found
    for i,(a,b) in enumerate(zip_longest(rows(base,table),rows(case,table)),1):
        if a!=b:
            return i,a,b


def _native_difference(a,b,skip):
    header = a.readline()
    if not header.endswith(b"\n") or b'"' in header:
        return NotImplemented
    row = 1
    if skip:
        # A shared suffix contains no header. The first skip bytes come from a itself.
        left = skip-len(header)
        if left<0:
            raise ValueError("prefix splits the header")
        last = b"\n"
        while left:
            block = a.read(min(left,65536))
            if not block:
                raise ValueError("short shared prefix")
            joined = last+block
            if b'"' in block or b"\n\n" in joined or b"\n\r\n" in joined:
                return NotImplemented
            row += block.count(b"\n")
            last = joined[-2:]
            left -= len(block)
        if not last.endswith(b"\n"):
            raise ValueError("prefix splits a native row")
    elif header!=b.readline():
        return NotImplemented
    for i,(x,y) in enumerate(zip_longest(a,b),row):
        if (x in (b"\n",b"\r\n") or y in (b"\n",b"\r\n") or
                b'"' in (x or b"") or b'"' in (y or b"")):
            return NotImplemented
        if x!=y:
            def parse(line):
                if line is not None:
                    return next(csv.DictReader([header.decode(),line.decode()]))
            before,after = parse(x),parse(y)
            if before!=after:
                return i,before,after


def first_differences(base, case):
    """Find each table's first unequal record in native emission order."""
    common = prefix_parts(case) if base==case.parent/"base" and (case/"suffix").is_dir() else None
    out = []
    for table, clock in (("decisions", "send_ns"), ("responses", "time_ns"),
                         ("steps", "time_ns"), ("reservations", "time_ns"), ("resources", "time_ns"),
                         ("commands", "queued_ns"), ("rounds", "start_ns"), ("verification", "start_ns"),
                         ("wire", "ready_ns"), ("hops", "start_ns"), ("waits", "time_ns"),
                         ("slices", "start_ns"), ("loans", "time_ns"),
                         ("moves", "time_ns"), ("migration_hits", "time_ns"), ("restores", "time_ns"),
                         ("race", "decision_ns"), ("cancelled", "requested_ns"),
                         ("timeline", "time_ns"), ("models", "finish_ns"), ("tools", "end_ns"),
                         ("slo", "end_ns")):
        change = _first_record(base,case,table,common)
        if change:
            i,a,b = change
            times = [int(r[clock]) for r in (a,b) if r and int(r[clock])>=0]
            out.append(dict(table=table,row=i,event_ns=min(times,default=None),base=a,case=b))
    return out


def paired(base, case):
    def by_id(path):
        return {int(r["id"]):r for r in rows(path, "nodes")}
    left, right = by_id(base), by_id(case)
    tenants = {}
    for arm in (base,case):
        for row in rows(arm, "models"):
            key = int(row["id"])
            if tenants.setdefault(key, row["tenant"]) != row["tenant"]:
                raise ValueError(f"request {key} belongs to different tenants")
    for key in sorted(left.keys() | right.keys()):
        a, b = left.get(key, {}), right.get(key, {})
        delta = ""
        if a.get("result") == b.get("result") == "success":
            delta = int(b["end_ns"]) - int(a["end_ns"])
        loss = ("late" if delta != "" and delta > 0 else
                "lost" if a.get("result") == "success" and b.get("result") != "success" else "")
        yield dict(id=key, tenant=tenants.get(key,""), base=a.get("result","absent"), case=b.get("result","absent"),
                   base_end_ns=a.get("end_ns",""), case_end_ns=b.get("end_ns",""), delta_ns=delta, loss=loss)

def selection(eligible):
    """Rank measured arms. A forced assignment is never evidence of an unforced policy."""
    if not eligible:
        return dict(joint_target="no_candidate", best_observed=[], all_objectives_met=[],
                    min_cards=[], min_card_ns=[], min_cost=[])

    def score(r):
        return -r["joint_ok"], r["unsuccessful"], int(r["drained_ns"]), r["card_ns"]

    best = min(map(score, eligible))
    qualified = [r for r in eligible if r["objectives"] and r["joint_ok"] == r["objectives"]]

    def minimum(column):
        if not qualified or qualified[0][column] == "":
            return []
        limit = min(r[column] for r in qualified)
        return [r["run"] for r in qualified if r[column] == limit]

    return dict(best_observed=[r["run"] for r in eligible if score(r) == best],
                joint_target="feasible" if qualified else "infeasible" if eligible[0]["objectives"] else "no_objectives",
                all_objectives_met=[r["run"] for r in qualified],
                min_cards=minimum("cards"), min_card_ns=minimum("card_ns"), min_cost=minimum("cost_nano"))


def candidates(name, path, rules, minimum):
    """G's group_slo convention. Keep the task's declared start, even after a fallback."""
    fields = [line.split() for line in rules]
    best = {w[1] for w in fields if w[:1] == ["best"]}
    scores = {w[1]: int(w[2]) for w in fields if w[:1] == ["score"]}
    nodes = {r["id"]: r for r in rows(path, "nodes")}
    models = {r["id"]: r for r in rows(path, "models") if r["result"] == "success"}
    occurrences = {}
    for s in rows(path, "slo"):
        if s["terminal"] not in best:
            continue
        fields = (s["root"],s["terminal"],s["model_limit_ns"],s["end_limit_ns"])
        occurrence = occurrences.get(fields,0)
        occurrences[fields] = occurrence+1
        leaf = nodes[s["terminal"]]
        start = int(s["start_ns"])
        winner = leaf["winner"]
        record = dict(arm=name, root=s["root"], terminal=s["terminal"], start_ns=start, winner=winner,
                      model_limit_ns=fields[2], end_limit_ns=fields[3], occurrence=occurrence,
                      attempt="", dispatch_id="", model_ns="", usable_ns="", end_ns="", quality="",
                      minimum=minimum, fixed_joint=s["joint_ok"], group_joint=0, group_quality_joint=0)
        if leaf["result"] == "success":
            record["end_ns"] = int(leaf["end_ns"]) - start
        if winner != "-1":
            node, model = nodes[winner], models[winner]
            if node["result"] != "success" or not start <= int(node["arrival_ns"]) <= int(node["end_ns"]) <= int(leaf["arrival_ns"]):
                raise ValueError(f"{name} winner outside the declared task clock")
            quality = scores.get(winner, 0)
            elapsed = int(model["finish_ns"]) - start
            ok = (elapsed <= int(s["model_limit_ns"]) and leaf["result"] == "success"
                  and record["end_ns"] <= int(s["end_limit_ns"]))
            record.update(attempt=model["attempt"], dispatch_id=model["dispatch_id"], model_ns=elapsed,
                          usable_ns=int(node["end_ns"]) - start, quality=quality, group_joint=int(ok),
                          group_quality_joint=int(ok and quality >= minimum))
        yield record


def price_identity(fields):
    kind = fields[0]
    if kind == "RTX4090":
        return fields[1], "BF16"
    if kind == "SF18_FPM1":
        return fields[2].removeprefix("Qwen/"), "FP8"
    if kind == "SF21_STEP1":
        return fields[2],fields[3]
    raise ValueError("unknown device manifest "+kind)


def model_key(path):
    """Return a hashable ID -> (model, dtype) mapping, excluding rank and pricing."""
    file = part_file(path,"clock").with_suffix(".txt")
    if not file.exists():
        return ()
    prefix = prefix_parts(path).get(file.name,0) if file.parent != path else 0
    data = b"".join(prefix_blocks(path,file.name,prefix)) + file.read_bytes()
    name,*rows = data.decode("utf-8").splitlines()
    if name.startswith("fleet:"):
        bindings = {}
        for row in rows:
            worker,ident,*price = row.split()
            pair = price_identity(price)
            idx = int(ident)
            if bindings.setdefault(idx,pair) != pair:
                raise ValueError(f"conflicting model {idx} at {worker}")
        return tuple(sorted(bindings.items()))
    if name.startswith("4090-"):
        return ((0,(rows[-1].split()[0],"BF16")),)
    if name.startswith("fpm:"):
        return ((0,price_identity(rows[0].split())),)
    return ()



def report(source, dest, runs, budget, metadata, rates, minimum=None):
    summary, all_pairs, diff = [], [], {}
    effects, branch_diff = [], {}
    ledger = []
    winners = []
    counts = []
    if rates is not None:
        if set(rates) != set(runs) or any(not isinstance(table, dict) for table in rates.values()):
            raise ValueError("rates must supply a worker table for every study run")
        dump(dest / "rates.json", rates)
    comparable = set()
    identities = {}
    first = None
    for label, c in runs.items():
        job = metadata["jobs"][label]
        if job["exit"]:
            raise ValueError(f"cannot analyze failed run {label}")
        target = source / "results" / label
        with (source / (label + ".stdout")).open(encoding="utf-8", newline="") as f:
            results = list(csv.DictReader(f))
        if [row["arm"] for row in results] != (["base", "changed"] if c.get("branch") else ["single"]):
            raise ValueError(f"incomplete arm set for {label}")
        for row in results:
            arm = row["arm"]
            name = label if arm == "single" else label + "." + arm
            path = target if arm == "single" else target / arm
            r = summarize(name, path, row, budget, rates[label] if rates is not None else None, ledger)
            if c.get("no_feedback_stats"):
                r["fast_retired"] = ""
            r["intervention"] = int(c.get("target") is not None and arm != "base")
            summary.append(r)
            identities[name] = model_key(path)
            # Eligibility masks can change with a deployment, workload and SLO cannot.
            slo = tuple((s["root"], s["terminal"], s["model_limit_ns"], s["end_limit_ns"]) for s in rows(path, "slo"))
            rules = (source / c["rules"]).read_text(encoding="utf-8").splitlines()
            if minimum is not None:
                subset = list(candidates(name, path, rules, minimum))
                winners.extend(subset)
                fixed_best = sum(int(s["fixed_joint"]) for s in subset)
                other = r["joint_ok"] - fixed_best
                group = sum(s["group_joint"] for s in subset)
                qualified = sum(s["group_quality_joint"] for s in subset)
                counts.append(dict(arm=name, minimum=minimum, objectives=r["objectives"],
                                   fixed=r["joint_ok"], group=other+group, qualified=other+qualified,
                                   best_objectives=len(subset), best_fixed=fixed_best,
                                   best_group=group, best_qualified=qualified,
                                   samples=r["samples"], effective=r["effective"]))
            workload = tuple(x for x in rules if x.split()[:1] not in (["allow"], ["allow-d"]))
            comparable.add((c["templates"], c["jobs"], c.get("steps"), workload, slo,
                            json.dumps([c.get("cancel"), c.get("jitter")])))
            if first is None:
                first = path
            else:
                diff[name] = first_differences(first, path)
                pairs = list(paired(first, path))
                all_pairs.extend(dict(run=name, **p) for p in pairs)
                if arm == "changed":
                    # Within each deployment, only the pending assignment differs at the cut.
                    base = target / "base"
                    branch_diff[name] = diff[name] if first == base else first_differences(base, path)
                    local = pairs if first == base else paired(base, path)
                    for p in local:
                        effects.append(dict(base_run=label + ".base", run=name, **p))
            print(f'{name}   drain {r["drained_ns"]} ns   joint {r["joint_ok"]}/{r["objectives"]}'
                  f'   unsuccessful {r["unsuccessful"]}   cards {r["cards"]}')
    write_rows(dest / "summary.csv", summary)
    dump(dest / "models.json", identities)
    if ledger:
        write_rows(dest / "cost.csv", ledger)
    if minimum is not None:
        if not winners:
            raise ValueError("no SLO with a best-of terminal")
        write_rows(dest / "candidates.csv", winners)
        write_rows(dest / "objective_counts.csv", counts)
    if all_pairs:
        write_rows(dest / "pairs.csv", all_pairs)
        harmed = [dict(reference=summary[0]["run"], **p) for p in all_pairs if p["loss"]]
        harmed.extend(dict(reference=p["base_run"], **{k:v for k,v in p.items() if k!="base_run"})
                      for p in effects if p["loss"] and p["base_run"] != summary[0]["run"])
        if harmed:
            write_rows(dest / "losses.csv", sorted(harmed, key=lambda r:(r["tenant"], r["id"])))
    dump(dest / "differences.json", diff)
    if effects:
        write_rows(dest / "effects.csv", effects)
        dump(dest / "interventions.json", branch_diff)
    if budget or rates is not None:
        eligible = [r for r in summary if r["fits"]]
        if len(set(identities.values())) != 1:
            dump(dest / "choice.json", {"reason": "model or precision differs", "see": "models.json"})
        elif len(comparable) != 1:
            dump(dest / "choice.json", {"reason": "workload or objectives differ"})
        elif not eligible:
            dump(dest / "choice.json", {"reason": "no configuration within budget"})
        else:
            observed = selection(eligible)
            unforced = selection([r for r in eligible if not r["intervention"]])
            dump(dest / "choice.json", dict(budget=budget, **observed, unforced=unforced,
                 order=["max joint_ok", "min unsuccessful", "min drained_ns", "min card_ns"]))
            print("Joint target in budget incl. overrides", observed["joint_target"],
                  "/ unforced", unforced["joint_target"], "/ unforced best", ", ".join(unforced["best_observed"]))


def analyze(args):
    source = args.source.resolve(strict=True)
    metadata = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    spec = json.loads((source / "study.json").read_text(encoding="utf-8"))
    check_frozen(source, metadata)
    if "schema" in metadata and not metadata["complete"]:
        raise ValueError("finish the study with resume before analyzing")
    for label, c in spec["runs"].items():
        check_job(source, metadata, label, c)
    dest = args.out.resolve()
    if dest.exists():
        raise FileExistsError(dest)
    rates = json.loads(args.rates.read_text(encoding="utf-8-sig")) if args.rates else spec.get("rates")
    from tempfile import TemporaryDirectory
    with TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp)/"analysis"
        stage.mkdir()
        report(source, stage, spec["runs"], spec["budget"], metadata, rates, args.minimum)
        dump(stage / "source.json", dict(binary_sha256=metadata["binary_sha256"],
             manifest_sha256=digest(source / "manifest.json"), study_sha256=digest(source / "study.json"),
             study_id=metadata.get("study_id"), minimum=args.minimum,
             package_id=metadata.get("package_id"), parent=metadata.get("parent"),
             extensions=metadata.get("extensions"), analyzer_release=digest(ROOT/"C22.json"),
             reports={p.name:digest(p) for p in stage.iterdir()},
             analyzer_sha256=digest(Path(__file__))))
        stage.rename(dest)


def save_progress(dest, metadata):
    temp = dest / "manifest.tmp"
    dump(temp, metadata)
    temp.replace(dest / "manifest.json")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def check_frozen(dest, metadata):
    if "schema" in metadata or "study_id" in metadata:
        from runstate import check_manifest
        return check_manifest(sys.modules[__name__],dest,metadata)
    if "study_sha256" in metadata and digest(dest / "study.json") != metadata["study_sha256"]:
        raise ValueError("frozen study.json changed")
    for name, key in metadata["inputs"].items():
        if digest(dest / "inputs" / name) != key:
            raise ValueError(f"changed frozen asset {name}")
    for name, key in metadata.get("reports", {}).items():
        if digest(dest / name) != key:
            raise ValueError(f"changed derived report {name}")


def check_job(dest, metadata, label, config):
    if "schema" in metadata:
        from runstate import check_cell
        return check_cell(sys.modules[__name__],dest,metadata,label,config)
    job = metadata["jobs"].get(label)
    if not job or job["exit"]:
        raise ValueError(f"unfinished run {label}")
    if job["argv"] != [*command(config), "--out", "results/" + label]:
        raise ValueError(f"configuration does not match recorded arguments for {label}")
    for name, key in job.get("outputs", {}).items():
        if digest(dest / name) != key:
            raise ValueError(f"recorded output changed: {name}")


def execute(dest, binary, *, spec=None, directory=None, limit=None):
    from runstate import execute as run_cells
    return run_cells(sys.modules[__name__],dest,binary,spec=spec,directory=directory,limit=limit)



def run(args):
    study = Study.load(args.study)
    study.run(args.out, binary=args.binary, limit=args.limit)


def link_waits(path, own):
    """Account for head-of-line waiting on the FIFO link calendars."""
    waiting = [r for r in own if int(r["start_ns"]) > int(r["ready_ns"])]
    if not waiting:
        return []
    links = {r["link"]: [] for r in waiting}
    for hop in rows(path, "hops"):
        if hop["link"] in links and int(hop["end_ns"]) > int(hop["start_ns"]):
            links[hop["link"]].append(hop)
    def end(hop):
        return int(hop["end_ns"])
    for calendar in links.values():
        calendar.sort(key=end)
    commands = {r["serial"]: dict(kind=r["kind"], dispatch_id=r["id"]) for r in rows(path, "commands")}
    commands.update({r["serial"]: dict(kind=r["kind"], round=r["round"]) for r in rows(path, "wire")})
    result = []
    for hop in waiting:
        ready, start = int(hop["ready_ns"]), int(hop["start_ns"])
        calendar = links[hop["link"]]
        before = calendar[bisect_right(calendar, ready, key=end):bisect_right(calendar, start, key=end)]
        busy = sum(end(h) - max(ready, int(h["start_ns"])) for h in before)
        result.append(dict(serial=hop["serial"], ordinal=hop["ordinal"], link=hop["link"],
                           wait_ns=start - ready, busy_ns=busy, reserved_idle_ns=start - ready - busy,
                           predecessors=[{**h, **commands[h["serial"]]} for h in before]))
    return result


def request_data(path, logical_id):
    if part_file(path,"selection").is_file():
        raise ValueError("inspect requires audit detail. Run this arm without select_output for grants and per-token evidence")
    models = [r for r in rows(path,"models") if int(r["id"]) == logical_id]
    dispatches = {r["dispatch_id"] for r in models}
    out = {"models":models}
    for table in ("nodes","tools","responses","decisions","timeline","prompts","steps","generation"):
        out[table] = [r for r in rows(path,table) if int(r["id"]) == logical_id]
    out["race"] = [r for r in rows(path, "race") if str(logical_id) in (r["first_success"], r["id"])]
    out["pool"] = [r for r in rows(path, "pool") if r["dispatch_id"] in dispatches]
    for table in ("requests","reservations","commands","cancelled","waits","moves","migration_hits",
                  "restores","grants","span_members","merged"):
        out[table] = [r for r in rows(path,table) if r["id"] in dispatches]
    spans = {r["span"] for r in out["span_members"]}
    out["spans"] = [r for r in rows(path, "spans") if r["span"] in spans]
    # These records include shared work. Do not sum them across requests.
    batches = {r["round"] for r in out["grants"]}
    for table in ("rounds","verification","groups","tensor","expert","pipeline","wire","device_nodes"):
        out[table] = [r for r in rows(path, table) if r["round"] in batches]
    serials = {r["serial"] for table in ("commands", "wire") for r in out[table]}
    out["hops"] = [r for r in rows(path, "hops") if r["serial"] in serials]
    if part_file(path,"slices").is_file():
        out["slices"] = [r for r in rows(path, "slices") if r["serial"] in serials]
        intervals = {(r["link"],r["start_ns"],r["end_ns"]) for r in out["slices"]
                     if r["weight"] != r["total_weight"]}
        out["competing"] = [r for r in rows(path, "slices") if r["serial"] not in serials and
                            (r["link"],r["start_ns"],r["end_ns"]) in intervals]
    else:
        out["link_waits"] = link_waits(path, out["hops"])
    out["slo"] = [r for r in rows(path,"slo") if str(logical_id) in (r["root"],r["terminal"])]
    if not out["nodes"]:
        raise ValueError("no such workflow node in this arm")
    return out


def inspect(args):
    print(json.dumps(request_data(args.arm, args.id), indent=2))


class Study:
    """A mutable study description. Paths in it resolve against directory."""
    def __init__(self, directory, spec):
        self.directory = Path(directory).resolve()
        self.spec = spec

    @classmethod
    def from_agent(cls, declaration, source, directory, *, mode, controls=None):
        from capabilities import agent_input
        return agent_input(declaration,source,directory,mode,controls)

    @classmethod
    def load(cls, file):
        path = Path(file).resolve(strict=True)
        if path.name == "study.json" and (path.parent/"bundle.json").is_file():
            from research_api import check_bundle
            check_bundle(path.parent)
        return cls(path.parent, read_json(path))

    def bundle(self, directory):
        from research_api import bundle
        return bundle(self, directory)

    @classmethod
    def from_csv(cls, path, directory, **options):
        import workload
        return cls.load(workload.convert(Path(path), Path(directory), **options))

    def configure(self, **options):
        self.spec.setdefault("common", {}).update(options)
        return self

    def matrix(self, **axes):
        self.spec.pop("runs", None)
        self.spec["matrix"] = axes
        return self

    def save(self, filename):
        path = Path(filename)
        if path.parent.resolve() != self.directory:
            raise ValueError("save beside the original description to preserve relative paths")
        with path.open("x", encoding="utf-8") as out:
            json.dump(self.spec, out, ensure_ascii=False, indent=2)

    def run(self, directory, *, binary=BINARY, limit=None):
        execute(directory, binary, spec=self.spec, directory=self.directory, limit=limit)
        return Results(directory)


def differences(base,case,*,records=None):
    by_arm = []
    for path in (base,case):
        arm = {}
        occurrences = {}
        for r in rows(path,"slo"):
            fields = (r["root"],r["terminal"],r["model_limit_ns"],r["end_limit_ns"])
            n = occurrences.get(fields,0)
            occurrences[fields] = n+1
            arm[(*fields,n)] = r
        by_arm.append(arm)
    objectives = []
    for key in sorted(by_arm[0].keys() | by_arm[1].keys(), key=lambda x:tuple(map(int,x))):
        root,terminal,model_limit,end_limit,n = key
        a,b = (arm.get(key,{}) for arm in by_arm)
        if a and b and a["tenant"] != b["tenant"]:
            raise ValueError(f"objective {root}/{terminal} belongs to different tenants")
        objectives.append(dict(root=root, terminal=terminal, tenant=(a or b).get("tenant",""),
            model_limit_ns=model_limit, end_limit_ns=end_limit, occurrence=n,
            base_joint=a.get("joint_ok","absent"), case_joint=b.get("joint_ok","absent"),
            base_end_ns=a.get("end_ns",""), case_end_ns=b.get("end_ns","")))
    if records is None:
        records = first_differences(base,case)
    return dict(records=records,requests=list(paired(base,case)),objectives=objectives)


class Results:
    def __init__(self, directory):
        self.directory = Path(directory).resolve(strict=True)

    @property
    def complete(self):
        m = read_json(self.directory / "manifest.json")
        if "schema" in m or "study_id" in m:
            check_frozen(self.directory,m)
            # A grouped manifest just checked every projection via recover06.check.
            if m["complete"] and "cut_group" not in m:
                for label,config in read_json(self.directory/"study.json")["runs"].items():
                    check_job(self.directory,m,label,config)
            return m["complete"]
        return m.get("complete", "study_sha256" not in m and (self.directory / "summary.csv").exists())

    @property
    def summary(self):
        return list(rows(self.directory, "summary")) if self.complete else []

    @property
    def choice(self):
        if not self.complete:
            return None
        path = self.directory / "choice.json"
        m = read_json(self.directory / "manifest.json")
        if "schema" in m and path.name not in m["reports"]:
            return None
        return read_json(path) if path.is_file() else None

    def resume(self, *, binary=BINARY, limit=None):
        execute(self.directory, binary, limit=limit)
        return self

    def arm(self, label):
        if not re.fullmatch(r"[\w-]+(?:\.(base|changed))?", label):
            raise ValueError(f"expected a run or run.base / run.changed: {label}")
        path = self.directory / "results" / Path(*label.split("."))
        run = label.partition(".")[0]
        spec = read_json(self.directory / "study.json")
        if run not in spec["runs"]:
            raise ValueError(f"unknown run {run}")
        metadata = read_json(self.directory / "manifest.json")
        if "locked06" in spec.get("provenance",{}):
            from cut06 import complete_group
            complete_group(self.directory,metadata)
        else:
            check_frozen(self.directory, metadata)
            check_job(self.directory, metadata, run, spec["runs"][run])
        if not part_file(path,"flow_summary").is_file():
            raise ValueError(f"no completed arm {label}")
        return path

    def policy_budget(self, *, cost_nano=None):
        from policy_review import review
        return review(self,cost_nano)

    def deploy(self, reference, *others):
        from deployment import decide
        return decide(self,reference,others)

    def agent_pair(self, **selection):
        from capabilities import agent_pair
        return agent_pair(self,**selection)

    def joint_price(self, grid, *, choices, observations=(), rerouted=None):
        from capabilities import joint_price
        return joint_price(self,grid,choices,observations,rerouted)

    def external_device(self, arm, number, *, target, model_names, **limits):
        from capabilities import external_device
        return external_device(self,arm,number,target,model_names,limits)

    def request(self, arm, logical_id):
        return request_data(self.arm(arm), int(logical_id))

    def trace(self, arm, *, source_id=None, key=None, logical_id=None, follow=()):
        from research_api import trace
        return trace(self, arm, source_id, key, logical_id, follow)

    def audit_resources(self, arm, *, links=(), rerouted=()):
        from research_api import audit_resources
        return audit_resources(self, arm, links, rerouted)

    def decide_budget(self, grid, observations=()):
        from research_api import decide_budget
        return decide_budget(self, grid, observations)

    def execution_pair(self, left, right):
        from research_api import execution_pair
        return execution_pair(self, left, right)

    def audit_objectives(self, arm, *, minimum=9, analysis=None):
        from research_api import audit_objectives
        return audit_objectives(self, arm, minimum, analysis)

    def materialize(self, arm, directory):
        materialize(argparse.Namespace(arm=self.arm(arm), out=Path(directory)))

    def check_width(self):
        from width_audit import audit
        if not self.complete:
            raise ValueError("finish the width matrix before auditing")
        return audit(self.directory, read_json(self.directory / "study.json"), self)

    def robust(self, scenarios):
        """Intersect deployable choices over alternative batch price tables."""
        if not self.complete or not scenarios or not all(scenarios.values()):
            raise ValueError("need completed results and a nonempty scenario grid")
        spec = read_json(self.directory / "study.json")
        summary = {row["run"]:row for row in self.summary}
        names = list(next(iter(scenarios.values())))
        gaps = {d:{} for d in names}
        fixed, keys, feasible = {}, set(), {}
        for scenario, row in scenarios.items():
            if set(row) != set(names):
                raise ValueError("each scenario must include all deployments")
            feasible[scenario] = []
            for deployment, label in row.items():
                arm = self.arm(label)
                item = summary[label]
                if int(item["intervention"]):
                    raise ValueError("forced assignments cannot establish deployment feasibility")
                run = label.partition(".")[0]
                cfg = dict(spec["runs"][run])
                cfg.pop("clock", None)
                if fixed.setdefault(deployment,cfg) != cfg:
                    raise ValueError(f"non-clock setting changed for {deployment}")
                slos = list(rows(arm,"slo"))
                if not slos:
                    raise ValueError("missing deadlines")
                keys.add((model_key(arm), cfg["templates"], cfg["jobs"], cfg.get("steps"), cfg["rules"],
                          json.dumps([cfg.get("cancel"), cfg.get("jitter")]),
                          tuple((x["root"],x["terminal"],x["model_limit_ns"],x["end_limit_ns"]) for x in slos)))
                times = [(int(x[time]), int(x["start_ns"])+int(x[limit])) for x in slos
                         for time,limit in (("model_finish_ns","model_limit_ns"),("end_ns","end_limit_ns"))]
                gap = None
                if int(item["fits"]) and all(t>=0 for t,_ in times):
                    gap = max(t-limit for t,limit in times)
                    if gap <= 0:
                        feasible[scenario].append(deployment)
                gaps[deployment][scenario] = gap
        if len(keys) != 1:
            raise ValueError("models, tasks or objectives differ")
        worst = {d:max(g.values()) if None not in g.values() else None for d,g in gaps.items()}
        finite = [v for v in worst.values() if v is not None]
        return dict(gap_ns=gaps, feasible=feasible, worst_gap_ns=worst,
                    all_scenarios=[d for d,v in worst.items() if v is not None and v<=0],
                    least_uniform_relaxation_ns=max(0,min(finite)) if finite else None)

    def compare(self, base, case, tenant=None):
        from research_api import receipt
        origin = receipt(self)
        result = differences(self.arm(base), self.arm(case))
        result.update(origin,base=base,case=case)
        result["arms"] = [r for r in self.summary if r["run"] in (base,case)]
        if tenant is not None:
            result["global_records"] = result.pop("records")
            for key in ("requests","objectives"):
                result[key] = [r for r in result[key] if r["tenant"] == str(tenant)]
        return result


def import_csv(args):
    study = Study.from_csv(args.path, args.out, mix=args.mix, start=args.start, n=args.count,
                           width=args.width, accept=args.accept, offset_ns=args.offset_ns,
                           label_base=args.label_base, external_limit_ns=args.external_limit_ns,
                           stable_input=args.stable_input)
    print(study.directory / "study.json")


def compare_cli(args):
    results = Results(args.source)
    if args.command == "check-width":
        result = results.check_width()
    elif hasattr(args, "scenarios"):
        result = results.robust(read_json(args.scenarios))
    else:
        result = results.compare(args.base, args.case, args.tenant)
    if args.out:
        with args.out.open("x", encoding="utf-8") as f:
            json.dump(result, f, indent=2)
    else:
        print(json.dumps(result, indent=2))


def import_kvt(args):
    import kvt_input
    if args.guard and not args.tail:
        raise ValueError("--guard needs --tail")
    if args.draft_ns < 0:
        raise ValueError("negative draft price")
    kvt_input.convert(args.input, args.out, args.start, args.count, digest)
    kvt_input.study(args.out, args.tail, args.draft_ns, args.guard)


def audit_kvt(args):
    import kvt_input
    records = kvt_input.compare(args.inputs, [args.source], digest)
    with args.out.open("x", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True, dest="command")
    launch = sub.add_parser("run", help="run a study in a fresh directory")
    launch.add_argument("study", type=Path)
    launch.add_argument("--binary", type=Path, default=BINARY)
    launch.add_argument("--limit", type=int, help="pause after N new runs")
    launch.add_argument("--out", type=Path, required=True)
    launch.set_defaults(func=run)
    resume = sub.add_parser("resume", help="verify the snapshot and run only unfinished cells")
    resume.add_argument("source", type=Path)
    resume.add_argument("--binary", type=Path, default=BINARY)
    resume.add_argument("--limit", type=int)
    resume.set_defaults(func=lambda a: Results(a.source).resume(binary=a.binary, limit=a.limit))
    compare = sub.add_parser("compare", help="compare two named arms and their joint objectives")
    compare.add_argument("source", type=Path)
    compare.add_argument("base")
    compare.add_argument("case")
    compare.add_argument("--tenant", type=int)
    compare.add_argument("--out", type=Path)
    compare.set_defaults(func=compare_cli)
    robust = sub.add_parser("robust", help="intersect feasible deployments across price scenarios")
    robust.add_argument("source", type=Path)
    robust.add_argument("scenarios", type=Path)
    robust.add_argument("--out", type=Path)
    robust.set_defaults(func=compare_cli)
    widths = sub.add_parser("check-width", help="verify task identity before comparing widths and page order")
    widths.add_argument("source", type=Path)
    widths.add_argument("--out", type=Path)
    widths.set_defaults(func=compare_cli)
    ingest = sub.add_parser("import-csv", help="convert a CSV into a self-contained study")
    ingest.add_argument("path", type=Path)
    ingest.add_argument("--out", type=Path, required=True)
    ingest.add_argument("--mix", type=Path)
    ingest.add_argument("--start", type=int, default=0)
    ingest.add_argument("--count", type=int)
    ingest.add_argument("--width", type=int, default=4)
    ingest.add_argument("--accept", type=int, default=2)
    ingest.add_argument("--offset-ns", type=int, default=0)
    ingest.add_argument("--label-base", type=int, default=1<<61)
    ingest.add_argument("--stable-input", action="store_true", help="canonical CSV order and append-stable identities")
    ingest.add_argument("--external-limit-ns", type=int, help="fixed model and end limit for each imported root")
    ingest.set_defaults(func=import_csv)
    reader = sub.add_parser("analyze", help="derive a new report from completed runs without simulation")
    reader.add_argument("source", type=Path)
    reader.add_argument("--rates", type=Path, help="reprice allocated rank time using a JSON rate table")
    reader.add_argument("--minimum", type=int, help="also score best-of terminals at this minimum quality")
    reader.add_argument("--out", type=Path, required=True)
    reader.set_defaults(func=analyze)
    convert = sub.add_parser("import-kvt", help="convert an independent KVT1 slice into a two-P two-D study")
    convert.add_argument("input", type=Path)
    convert.add_argument("--start", type=int, default=0)
    convert.add_argument("--count", type=int, required=True)
    convert.add_argument("--draft-ns", type=int, default=1000)
    convert.add_argument("--tail", type=Path)
    convert.add_argument("--guard", type=Path)
    convert.add_argument("--out", type=Path, required=True)
    convert.set_defaults(func=import_kvt)
    audit = sub.add_parser("audit-kvt", help="audit a completed import-kvt study and save per-chain comparisons")
    audit.add_argument("inputs", type=Path)
    audit.add_argument("source", type=Path)
    audit.add_argument("--out", type=Path, required=True)
    audit.set_defaults(func=audit_kvt)
    export = sub.add_parser("materialize", help="export a shared changed arm from its base and suffix")
    export.add_argument("arm", type=Path)
    export.add_argument("--out", type=Path, required=True)
    export.set_defaults(func=materialize)
    query = sub.add_parser("inspect", help="query one logical request without rerunning")
    query.add_argument("arm", type=Path)
    query.add_argument("id", type=int)
    query.set_defaults(func=inspect)
    from research_api import register
    register(sub)
    from capabilities import register_queries
    register_queries(sub)
    from policy_review import register as register_budget
    register_budget(sub)
    args = parser.parse_args()
    try:
        args.func(args)
    except (ValueError, FileNotFoundError, FileExistsError, RuntimeError) as error:
        parser.exit(2, f"study: {error}\n")


if __name__ == "__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    main()
