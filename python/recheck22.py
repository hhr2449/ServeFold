"""Recheck service-level thresholds using the exact archived joint request distribution."""
import argparse
from fractions import Fraction
import json
from pathlib import Path
import struct

import cluster
from api18 import load, native_limits, plan_number, save, thresholds
from version20 import VERSION
from workload import digest

FORMAT = "servefold-ttft-e2e-output-le-v1"
ROW = struct.Struct("<qqi")
FILES = ("latencies.bin","metrics.json","config.json")


def seal(folder, trace_hash, rows):
    if (folder/"latencies.bin").stat().st_size != rows * ROW.size:
        raise ValueError("invalid archived row count")
    save(folder/"latencies.json",dict(format=FORMAT,version=VERSION,trace_sha256=trace_hash,
          rows=rows,files={k:digest(folder/k) for k in FILES}))


def count_slow(table, bounds):
    good = 0
    t, e = (bounds.get(k, 2**63) for k in ("ttft","e2e"))
    p = bounds.get("tpot")
    with table.open("rb") as f:
        while block := f.read(ROW.size * 32768):
            for first, end, d in ROW.iter_unpack(block):
                good += first<=t and end<=e and (d==1 or p is None or
                          (end-first)*p.denominator <= (d-1)*p.numerator)
    return good


def counts(table, rows, limits):
    result = [None]*len(limits)
    native = []
    for i,slo in enumerate(limits):
        args = native_limits(slo)
        if args is None:
            result[i] = count_slow(table,slo[0])
        else:
            native.append((i,args))
    binary = cluster.CORE.with_name("servefold-cluster")
    for start in range(0,len(native),256):
        batch = native[start:start+256]
        cmd = [binary,"--recount22",table,*(str(v) for _,a in batch for v in a)]
        record, = cluster.native(cmd)
        if record['rows'] != rows:
            raise ValueError("archive row count changed")
        for (i,_),good in zip(batch,record["good"],strict=True):
            result[i] = good
    return result


def assess(metrics, limits, good):
    bounds, rate, throughput = limits
    n = metrics['requests']
    span = metrics['finish_ns']
    breaches = []
    if good < rate*n:
        breaches.append("min_rate")
    if throughput and (not span or metrics["outputs"]*10**9 < span*throughput):
        breaches.append("min_tokens_s")
    for name,bound in bounds.items():
        if not name.startswith("p"):
            continue
        value = metrics[name+"_ns"]
        if name.endswith("tpot") and value is not None:
            value = Fraction(metrics[name+"_numerator_ns"],metrics[name+"_denominator"])
        if value is None or value>bound:
            breaches.append(name+"_ms")
    return dict(slo_good=good,slo_rate=good/n,feasible=not breaches,violations=breaches)


def recheck(run, slo):
    """Return joint counts and feasibility for one SLO object or a list of them."""
    base = Path(run).resolve()
    if (base/"index22.json").is_file():
        if load(base/"index22.json")["kind"]=="scale":
            from report22 import verify
            verify(base)
            base=base/"run"
        else:
            from rescore22 import rescore
            return rescore(base,slo if isinstance(slo,list) else [slo])
    folder = base/"000000"
    spec = load(folder/"latencies.json")
    if spec["format"] != FORMAT or spec["version"] != VERSION:
        raise ValueError("unsupported latency format or version")
    for name in FILES:
        if digest(folder/name)!=spec["files"][name]:
            raise ValueError("archive changed: "+name)
    metrics = load(folder/"metrics.json")
    n = metrics["requests"]
    table = folder/"latencies.bin"
    if n<1 or n!=spec["rows"] or table.stat().st_size!=n*ROW.size:
        raise ValueError("invalid latency table length")
    all_slo = slo if isinstance(slo,list) else [slo]
    if not all_slo:
        raise ValueError("empty SLO list")
    limits = [thresholds(item) for item in all_slo]
    values = counts(table,n,limits)
    return dict(rows=n,archive_sha256=spec["files"]["latencies.bin"],trace_sha256=spec["trace_sha256"],
                results=[dict(slo=specification,**assess(metrics,limit,good))
                         for specification,limit,good in zip(all_slo,limits,values,strict=True)])


def cli(argv):
    p=argparse.ArgumentParser(description=__doc__,prog="servefold recheck")
    p.add_argument("--run",type=Path,required=True)
    p.add_argument("--slo",type=Path,required=True,help="JSON object or list of SLO objects")
    p.add_argument("--out",type=Path)
    args=p.parse_args(argv)
    try:
        report=recheck(args.run,json.loads(args.slo.read_bytes(),parse_float=plan_number))
        if args.out:
            with args.out.open("x",encoding="utf-8") as f:
                json.dump(report,f,indent=2)
                f.write("\n")
        print(json.dumps(report))
    except (ValueError,KeyError,OSError,ZeroDivisionError) as e:
        p.error(str(e))
