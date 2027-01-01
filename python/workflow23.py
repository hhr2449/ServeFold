"""Run the installed replica-pool workflow on local public data."""
from pathlib import Path
from runpy import run_path
import sys


def cli(argv):
    if sys.version_info < (3,11):
        raise ValueError("workflow23 requires Python 3.11 or later")
    path=Path(__file__).resolve().parents[1]/"experiments/workflow22/workflow.py"
    try:
        run_path(str(path))["cli"](argv)
    except ModuleNotFoundError as exc:
        if exc.name!="pyarrow":
            raise
        raise ValueError(f"Parquet input needs PyArrow. Run {path} with a Python 3.11+ interpreter that includes PyArrow 25, or use packed JSONL lengths.") from exc
