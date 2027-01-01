"""Load the same standalone POLARIS audit from the CLI and Python SDK."""
from pathlib import Path
from runpy import run_path

_SCRIPT=Path(__file__).resolve().parents[1]/"experiments/workflow22/cohort23.py"


def run(paths, *, lock=None):
    """Select on the first lock steps, then evaluate without changing that selection."""
    return run_path(str(_SCRIPT))["run"](paths,lock=lock)


def cli(argv):
    return run_path(str(_SCRIPT))["cli"](argv)
