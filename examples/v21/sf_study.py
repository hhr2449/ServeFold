"""C28 bindings from a committed Results directory to sf_budget."""
import csv
import json
from pathlib import Path

from sf_calibration import integer
from sf_budget import limiting_objective


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _rows(path):
    with path.open(encoding="utf-8-sig",newline="") as stream:
        return list(csv.DictReader(stream))


def samples(path, *, isolated=False):
    rows = _rows(Path(path))
    if isolated:
        for row in rows:
            row.setdefault("scope","isolated")
    return rows


def _network(root, cfg, prices):
    kind, path = cfg["topology"].split(":",1)
    if kind != "paths" or not cfg.get("share_links"):
        raise ValueError("explicit shared paths required")
    content = (root/path).read_text().splitlines()
    n = int(content[0])
    links = [tuple(map(int,line.split())) for line in content[1:n+1]]
    kv = tuple(tuple(r.split()) for r in content[n+1:] if r.strip())
    wire = tuple(tuple(r.split()) for r in (root/cfg["wire_routes"]).read_text().splitlines()
                 if r.strip())
    referenced = {str(int(i)) for r in kv for i in r[3:]}
    referenced.update(str(int(i)) for r in wire for i in r[4:])
    for k,pair in prices.items():
        if integer(k) >= n or (k in referenced and tuple(pair) != links[int(k)]):
            raise ValueError(f"wrong calibration for link {k}")
    fixed = tuple((i,v) for i,v in enumerate(links) if str(i) not in prices)
    return (n,kv,fixed),wire,sorted(set(prices)-referenced)


def _bind(root, study, grid, identity, read_cell):
    # Deployments may change device routes or the loan policy. All other
    # inputs, topology paths, non-calibrated link prices and rates are fixed.
    fixed = None
    policies = {}
    worlds = {}
    quote = grid.get("quote")
    budget = dict(study["budget"])
    if quote is not None:
        if study.get("rates") is not None or "cost_nano" in budget:
            raise ValueError("do not replace a committed tariff with a hypothetical one")
        if not quote["source"].strip():
            raise ValueError("missing quote source")
        budget["cost_nano"] = integer(quote["cost_nano"])
    for name,case in grid["worlds"].items():
        cells = {}
        for route,label in case["runs"].items():
            run,_,arm = label.partition(".")
            arm = arm or "single"
            if run not in study["runs"]:
                cells[route] = dict(run=run,arm=arm,committed=False)
                continue
            cfg = {**study.get("common",{}),**study["runs"][run]}
            if cfg["page_bytes"] != grid["page_bytes"]:
                raise ValueError("page size mismatch")
            layout,wire,unused = _network(root,cfg,case["prices"])
            policy = (wire,cfg.pop("borrow",[]))
            if policies.setdefault(route,policy) != policy:
                raise ValueError(f"deployment changed for {route}")
            del cfg["topology"],cfg["wire_routes"]
            rates = quote["rates"] if quote is not None else (study.get("rates") or {}).get(run)
            key = cfg,layout,rates
            if fixed is None:
                fixed = key
            elif key != fixed:
                raise ValueError(f"non-routing setting or tariff changed at {label}")
            cell = read_cell(name,route,label,run,arm,rates)
            cells[route] = dict(cell,study_id=identity,world=name,route=route,
                                run=run,arm=arm,unreferenced_links=unused)
        worlds[name] = dict(prices=case["prices"],cells=cells)
    return dict(grid,worlds=worlds,study_id=identity,budget=budget)


def from_results(results, grid):
    """Only committed cells from one current ServeFold Results directory."""
    root = Path(results.directory)
    manifest = load(root/"manifest.json")
    if manifest.get("schema") != "ServeFold.study/28" or not results.complete:
        raise ValueError("study not committed")
    study = load(root/"study.json")
    identity = manifest["study_id"]
    summary = {}
    for row in _rows(root/"summary.csv"):
        if row["run"] in summary:
            raise ValueError("duplicate summary arm")
        summary[row["run"]] = row
    goals = None

    def read_cell(name,route,label,run,arm,rates):
        nonlocal goals
        row = summary.get(label)
        if row is None or manifest["jobs"].get(run,{}).get("exit") != 0:
            return dict(committed=False)
        # C28 Results.complete already verified all jobs and report digests.
        if arm not in ("single","base","changed") or label != (run if arm=="single" else run+"."+arm):
            raise ValueError("invalid arm label")
        path = root/"results"/run
        if arm != "single":
            path /= arm
        if integer(row["intervention"]):
            return dict(committed=True,intervention=1)
        if arm == "changed" and study["runs"][run].get("share_prefix"):
            raise ValueError("materialize the branch before pricing it")
        alloc = _rows(path/"allocation.csv")
        groups = {}
        quoted_cost = 0
        for r in alloc:
            worker = r["stage"]+r["worker"]
            if worker in groups:
                raise ValueError(f"duplicate physical group {worker}")
            n = integer(r["ranks"],1)
            if (integer(r["allocated_ns"]) != integer(row["drained_ns"]) or
                    integer(r["card_ns"]) != n*integer(r["allocated_ns"])):
                raise ValueError(f"unreconciled card time at {label}/{worker}")
            rate = integer(rates[worker]) if rates is not None else None
            groups[worker] = [n,rate]
            if rate is not None:
                quoted_cost += rate*integer(r["card_ns"])
        if ((rates is not None and set(groups)!=set(rates))
                or sum(integer(r["configured_pages"]) for r in alloc)!=integer(row["pages"])):
            raise ValueError(f"worker rates or page allocation mismatch at {label}")
        slos = _rows(path/"slo.csv")
        keys = sorted((s["root"],s["terminal"],s["model_limit_ns"],s["end_limit_ns"]) for s in slos)
        if len(keys)!=integer(row["objectives"]):
            raise ValueError("objective denominator differs from the committed summary")
        if goals is None:
            goals = keys
        elif goals != keys:
            raise ValueError("root population or time limits changed")
        if sum(integer(s["joint_ok"]) for s in slos) != integer(row["joint_ok"]):
            raise ValueError("joint deadline count differs from committed SLOs")
        bound = dict(row,committed=True,groups=groups if rates is not None else None,
                     limiting_objective=limiting_objective(slos))
        if grid.get("quote") is not None:
            bound["cost_nano"] = quoted_cost
        return bound

    return _bind(root,study,grid,identity,read_cell)
