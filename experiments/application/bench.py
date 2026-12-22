"""Linux process timing for the public experiments. Run from the repository root."""
import csv
import hashlib
import json
import os
from pathlib import Path
import resource
import subprocess
import time


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def table(path, rows):
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def load(path):
    return json.loads(path.read_text())


def metrics(path):
    with (path / "metrics.jsonl").open() as f:
        return [json.loads(line) for line in f]


def children_cpu():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def command(log, argv):
    """Wrap one cold command, counting child startup, stdout, storage and exit."""
    args = list(map(str, argv))
    with log.with_suffix(".stdout").open("x") as out, log.with_suffix(".stderr").open("x") as err:
        cpu = children_cpu()
        epoch = time.time_ns()
        start = time.monotonic()
        p = subprocess.run(args, stdout=out, stderr=err)
        end = time.monotonic()
        result = dict(command=args, started_unix_ns=epoch, start_s=start, end_s=end, wall_s=end-start,
                      cpu_s=children_cpu()-cpu, affinity=sorted(os.sched_getaffinity(0)), exit=p.returncode)
    save(log.with_suffix(".timing.json"), result)
    print(log.name, f'{end-start:.4f} s', flush=True)
    p.check_returncode()
    return result


def simulate(path, action, trace, *options):
    return command(path, ["./servefold", action, trace, "--out", path, *options])
