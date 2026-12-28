"""ServeFold intervention SDK. The installed PD SDK uses its own isolated module path."""
from pathlib import Path
import json
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT/"examples/v21/intervention.py"


def evaluate(argv):
    """Return a JSON-compatible receipt. Relative paths belong to the caller."""
    proc = subprocess.run([sys.executable,"-I","-B",str(WORKER),*map(str,argv)],
                          stdout=subprocess.PIPE)
    if proc.returncode:
        raise ValueError(f"intervention failed with status {proc.returncode}")
    return json.loads(proc.stdout)


def cli(argv):
    # The worker sends progress and argparse's help to stderr for JSON clients.
    help_stream = sys.stdout if "-h" in argv or "--help" in argv else None
    status = subprocess.run([sys.executable,"-I","-B",str(WORKER),*argv],stderr=help_stream).returncode
    if status:
        raise SystemExit(status)


if __name__=="__main__":
    sys.exit(cli(sys.argv[1:]))
