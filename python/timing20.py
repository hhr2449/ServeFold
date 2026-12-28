"""Linux wall time, waited CPU and concurrent process-tree RSS for one execution."""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from api18 import ROOT, save
from workload import digest


def sample(pid, page_size, inspect_thread=None):
    """Sample the caller's tree only. The parent and children may share resident pages."""
    pending = [pid]
    visited = set()
    total = misses = 0
    while pending:
        current = pending.pop()
        if current in visited:
            continue
        path = Path("/proc")/str(current)
        try:
            total += int((path/"statm").read_text().split()[1])*page_size
            visited.add(current)
            for task in (path/"task").iterdir():
                if inspect_thread is not None:
                    inspect_thread(int(task.name))
                pending.extend(map(int,(task/"children").read_text().split()))
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            misses += 1
    return total,len(visited),misses


def clocks():
    return dict(monotonic_ns=time.monotonic_ns(), raw_ns=time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW),
                realtime_ns=time.time_ns(), observer_cpu_ns=time.process_time_ns())


def cpu_ticks(cpu):
    with open("/proc/stat") as stat:
        return next(list(map(int,line.split()[1:])) for line in stat if line.startswith(f"cpu{cpu} "))


def measured(command, *, cwd=None, env=None, stdout=None, stderr=None, interval_ms=10, expected_cpu=None):
    """Measure a trusted local command. The sampler stays outside the observed tree."""
    if sys.platform!="linux" or not Path("/proc/self/statm").exists():
        raise ValueError("process tree measurement needs Linux or WSL with procfs")
    stopped = threading.Event()
    page_size = os.sysconf("SC_PAGESIZE")
    samples = misses = peak_count = peak = peak_at = max_gap = 0
    masks = {}

    def inspect_thread(tid):
        mask = tuple(sorted(os.sched_getaffinity(tid)))
        if mask not in masks:
            masks[mask] = dict(cpus=mask, first_tid=tid, first_ns=time.monotonic_ns()-start, observations=0)
        masks[mask]["observations"] += 1

    def observe():
        nonlocal samples, misses, peak_count, peak, peak_at, max_gap
        previous = start
        while not stopped.is_set():
            rss, count, lost = sample(process.pid, page_size, inspect_thread if expected_cpu is not None else None)
            tick = time.monotonic_ns()
            max_gap = max(max_gap,tick-previous)
            previous = tick
            samples += 1
            misses += lost
            if rss > peak:
                peak, peak_count, peak_at = rss, count, tick-start
            stopped.wait(interval_ms/1000)

    audit = {}
    if expected_cpu is not None:
        audit.update(expected_cpu=expected_cpu,observer_cpus=sorted(os.sched_getaffinity(0)),
                     clk_tck=os.sysconf("SC_CLK_TCK"),ticks_before=cpu_ticks(expected_cpu))
    stamp = datetime.now(timezone.utc).isoformat()
    audit["before"] = clocks()
    start = time.monotonic_ns()
    process = subprocess.Popen(command,cwd=cwd,env=env,stdout=stdout,stderr=stderr)
    thread = threading.Thread(target=observe)
    thread.start()
    try:
        _,status,usage = os.wait4(process.pid,0)
        wall = time.monotonic_ns()-start
        audit["waited"] = clocks()
        process.returncode = os.waitstatus_to_exitcode(status)
    finally:
        stopped.set()
        thread.join()
    audit["joined"] = clocks()
    if expected_cpu is not None:
        audit.update(ticks_after=cpu_ticks(expected_cpu),sampled_affinity=list(masks.values()),
                     cpu_exceeds_wall=(usage.ru_utime+usage.ru_stime)>wall/1e9)
    return dict(started_utc=stamp, clock_audit=audit, command=list(map(str,command)), returncode=process.returncode,
                wall_s=wall/1e9, cpu_s=usage.ru_utime+usage.ru_stime,
                user_s=usage.ru_utime, system_s=usage.ru_stime,
                peak_bytes=peak or None, peak_processes=peak_count, peak_at_ns=peak_at if peak else None,
                sample_count=samples, interval_ms=interval_ms, max_gap_ms=max_gap/1e6,
                sampling_misses=misses, max_single_rss_kib=usage.ru_maxrss,
                input_blocks=usage.ru_inblock, output_blocks=usage.ru_oublock,
                scope="waited CPU, sampled tree RSS including shared pages per process, Linux 512-byte I/O blocks")


def cli(argv):
    p = argparse.ArgumentParser(prog="servefold measure",description=__doc__)
    p.add_argument("action",choices=("online","extend","cluster"))
    p.add_argument("args",nargs=argparse.REMAINDER)
    opt = p.parse_args(argv)
    locate = argparse.ArgumentParser(add_help=False,allow_abbrev=False)
    locate.add_argument("--out",type=Path,required=True)
    path = locate.parse_known_args(opt.args)[0].out
    if path.exists():
        p.error("choose a new output directory for this measurement")
    try:
        result = measured([sys.executable,"-B",ROOT/"servefold",opt.action,*opt.args])
        if result["returncode"]:
            raise SystemExit(result["returncode"])
        result["run_sha256"] = digest(path/"run.json")
        save(path/"execution.json",result)
    except (ValueError,OSError) as exc:
        p.error(str(exc))
