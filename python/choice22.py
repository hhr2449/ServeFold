"""Select 0 or 3 using only the visible queue and the frozen predictor."""
import argparse
import json
from pathlib import Path

from enable22 import select as baseline


def select(model, view):
    """Keep ordinary decoding subject to its own capacity bound."""
    if view["contract"] == "length":
        return baseline(model, view)
    if view["contract"] not in ("exact", "suffix"):
        raise ValueError("expected length, exact or suffix")
    check = baseline(model, dict(view, contract="length"))
    if check["status"] == "refused":
        return check
    return dict(status="fallback", action=0, reason="token_identity_uncertified")


def pool_choice(profile, view, *, limits_ns=None):
    """Predict using the calibrated suffix model and the bundled single-pool scheduler."""
    from runpy import run_path
    from types import SimpleNamespace
    from enablepool22 import load_model
    from guardchoice22 import choose
    pool = Path(__file__).resolve().parents[1]/"examples/v21/spec_pool22.py"
    scheduler = SimpleNamespace(run=run_path(str(pool))["run"])
    return choose(load_model(Path(profile)), view, scheduler, limits_ns)


def cli(argv):
    parser = argparse.ArgumentParser(prog="servefold decode-choice", description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("view", type=Path)
    parser.add_argument("--pool", action="store_true", help="use the calibrated suffix profile and paging events")
    parser.add_argument("--joint-ns", nargs=2, type=int, metavar=("TTFT","E2E"),
                        help="with --pool require at least 90 percent to meet both limits")
    args = parser.parse_args(argv)
    if args.joint_ns and not args.pool:
        parser.error("--joint-ns requires --pool")
    try:
        view = json.loads(args.view.read_bytes())
        result = (pool_choice(args.model, view, limits_ns=args.joint_ns) if args.pool
                  else select(json.loads(args.model.read_bytes()), view))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(json.dumps(result))
