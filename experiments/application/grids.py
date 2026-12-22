"""Independent ID enumeration for the Qwen B pilot, held-out checks and subviews."""
from itertools import product
from pathlib import Path
from bench import load, save, sha

GRID = Path(__file__).with_name("grid.json")
PLAN = load(GRID)
AXES = ("pages", "batch", "budget", "chunk", "policy")
DEFAULT = PLAN["objective"]["default"]
MASTER = [dict(ordinal=i, **dict(zip(AXES, t)))
          for i, t in enumerate(product(*(PLAN["master_axes"][k] for k in AXES)))]


def filtered(cells, view):
    rows = [c for c in cells if all(c[k] in vals for k, vals in view["filter"].items())]
    if len(rows) != view["planned_cells"]:
        raise ValueError(view)
    return rows


GROUPS = {g["name"]: filtered(MASTER, g) for g in PLAN["grids"]}
PRIMARY = GROUPS["primary"]
VIEWS = {g["name"]: filtered(PRIMARY, g) for g in PLAN["selection_analysis"]["views"]}
PRIMARY_IDS = {c["ordinal"] for c in PRIMARY}
DELTA = [c for c in MASTER if c["ordinal"] not in PRIMARY_IDS]


def key(c):
    return tuple(c[k] for k in AXES)


def freeze(out):
    out.mkdir(parents=True)
    # Two cases per policy/chunk pair from seven capacities. Low capacity
    # and wide batches are deliberately paired with both budget extremes.
    plan = [(4352, 64, 256, 32), (4352, 64, 4096, 0), (4896, 32, 2048, 64),
            (5440, 16, 512, 128), (6528, 64, 1024, 0), (8704, 32, 2048, 32),
            (13056, 16, 4096, 64), (17408, 8, 256, 128)]
    pilot = [c for c in PRIMARY if key(c)[:-1] in plan]
    if len(pilot) != 16 or len(DELTA) != 8960 or len({key(c) for c in MASTER}) != 10240:
        raise ValueError("unexpected pilot or master size")
    save(out / "pilot.json", pilot)
    save(out / "delta.json", DELTA)
    save(out / "expected_ids.json", {g: [c["ordinal"] for c in v] for g, v in VIEWS.items()})
    save(out / "plan.json", dict(grid_sha256=sha(GRID), pilot=[c["ordinal"] for c in pilot],
         reference_rule="all view winners + default + preceding capacity, opposite policy and closest "
                        "same-page failed candidate by max normalized excess for each full search winner",
         transfer="all distinct development winners, plus default", clock="synthetic-position-v11",
         thresholds="ceil(105 * development default / 100), p90 TTFT and Drain separately",
         parallel="one native stream per worker, launch with taskset", dumps="validation only"))


if __name__ == "__main__":
    import sys
    freeze(Path(sys.argv[1]))
