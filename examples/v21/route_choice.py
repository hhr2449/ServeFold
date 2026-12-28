"""Compare alternative device routes across isolated link-price hypotheses.

Usage: python -B route_choice.py CANDIDATE/examples/v21 GRID.json NEW.json
Each grid cell names an existing frozen run. No simulator execution.
"""
from pathlib import Path
import json
import sys


def network(root, paths, routes):
    lines = (root/paths.removeprefix("paths:")).read_text().splitlines()
    n = int(lines[0])
    prices = [tuple(map(int,r.split())) for r in lines[1:1+n]]
    kv = tuple(tuple(r.split()) for r in lines[n+1:] if r.strip())
    device = tuple(tuple(r.split()) for r in (root/routes).read_text().splitlines() if r.strip())
    # An old cell may price a spare link differently. Ignore it only if
    # entirely absent from both routing tables, including unexecuted paths.
    used = {int(k) for r in kv for k in r[3:]} | {int(k) for r in device for k in r[4:]}
    return (n,kv),device,{k:prices[k] for k in used}


def compare(api, grid):
    cells = json.loads(grid.read_text())
    names = list(next(iter(cells.values())))
    if not names:
        raise ValueError("empty route list")
    common = None
    routes, sources, feasible, details = {}, {}, {}, {}
    for case,row in cells.items():
        if set(row) != set(names):
            raise ValueError("each calibration needs all routes")
        details[case] = {}
        prices = {}
        feasible[case] = []
        for deploy,(folder,run) in row.items():
            root = grid.parent/folder
            if folder not in sources:
                result = api.Results(root)
                if not result.complete:
                    raise ValueError(f"incomplete results in {folder}")
                spec = api.read_json(root/"study.json")
                binary = api.read_json(root/"manifest.json")["binary_sha256"]
                sources[folder] = result,spec,binary,{s["run"]:s for s in result.summary}
            result,spec,binary,summary = sources[folder]
            arm = result.arm(run)
            item = summary[run]
            if int(item["intervention"]):
                raise ValueError("forced assignment")
            cfg = dict(spec["runs"][run])
            layout,wire,active = network(root,cfg.pop("topology"),cfg.pop("wire_routes"))
            if routes.setdefault(deploy,wire) != wire:
                raise ValueError(f"device routes changed for {deploy}")
            for k,v in active.items():
                if prices.setdefault(k,v) != v:
                    raise ValueError(f"link {k} prices disagree inside {case}")
            slos = list(api.rows(arm,"slo"))
            if not slos:
                raise ValueError("missing objectives")
            objectives = [(r["root"],r["terminal"],r["model_limit_ns"],r["end_limit_ns"]) for r in slos]
            # Frozen input names are content-addressed. Hold all non-route
            # settings, the binary, objective definitions, rates and caps fixed.
            budget = spec["budget"]
            key = binary,cfg,layout,api.model_key(arm),objectives,spec["rates"][run],budget
            if common is None:
                common = key
            elif key != common:
                raise ValueError("non-routing condition changed")
            cost = int(item["cost_nano"])
            if int(item["cards"]) > budget["cards"] or int(item["pages"]) > budget["pages"]:
                raise ValueError("a larger cost limit cannot repair the physical budget")
            ok = sum(int(r["joint_ok"]) for r in slos)
            if ok == len(slos) and cost <= budget["cost_nano"]:
                feasible[case].append(deploy)
            details[case][deploy] = dict(run=run,joint_ok=ok,total=len(slos),cost_nano=cost,
                                         drained_ns=int(item["drained_ns"]))
    if len(set(routes.values())) != len(names):
        raise ValueError("identical device routes have different names")
    worst = {}
    for d in names:
        items = [r[d] for r in details.values()]
        if all(i["joint_ok"]==i["total"] for i in items):
            worst[d] = max(i["cost_nano"] for i in items)
    return dict(cells=details,feasible=feasible,budget=budget,
                all_scenarios=[d for d in names if all(d in r for r in feasible.values())],
                required_cost_nano=worst,least_common_budget=min(worst.values(),default=None))


if __name__ == "__main__":
    package,grid,out = map(Path,sys.argv[1:])
    sys.path.insert(0,str(package.resolve()))
    import study
    report = compare(study,grid)
    with out.open("x") as f:
        json.dump(report,f,indent=2)
        f.write("\n")
