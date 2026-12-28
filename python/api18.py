"""Config-driven service simulations and exact per-request grid summaries."""
import argparse
from array import array
from contextlib import ExitStack
from copy import deepcopy
from decimal import Decimal
import csv
from fractions import Fraction
from itertools import product
import json
import mmap
from pathlib import Path
import struct
import time
from types import SimpleNamespace

import cluster
import pd
from ranks20 import Ranks, fraction, tpot_key
from workload import digest

ROOT = Path(__file__).resolve().parents[1]
PERCENTILES = (50, 90, 95, 99)
LATENCIES = ('ttft', 'e2e', 'tpot')
GLOBAL = {'trace', 'out', 'slo', 'max_gpus', 'objective', 'cases'}
OPTIONS = {'cluster': ('engine', 'route', 'apc', 'admission', 'period_ns', 'delay_ns',
                       'assignments', 'routes', 'interaction', 'directory'),
           'pd': ('engine', 'events', 'transfer', 'routes')}


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def plan_number(text):
    value = float(text)
    # Thresholds are later converted with Fraction(str(value)). Retain the
    # original spelling if conversion to binary64 would change that fraction.
    return value if Decimal(str(value)) == Decimal(text) else text


def unique_config(pairs):
    result = {}
    for name,value in pairs:
        if name in result:
            raise ValueError(f"duplicate configuration key: {name}")
        result[name]=value
    return result


def load_config(path):
    text = path.read_text(encoding='utf-8-sig')
    cfg = json.loads(text,object_pairs_hook=unique_config)
    if not isinstance(cfg,dict):
        return cfg
    # Preserve arbitrary Python policy parameters. Only change SLO objects.
    if {"slo","reviews","budget"}&cfg.keys() or isinstance(cfg.get("common"),dict) and {"slo","gpu_hour_cost"}&cfg["common"].keys():
        precise = json.loads(text,parse_float=plan_number)
        if "slo" in cfg:
            cfg["slo"] = precise["slo"]
        for key in ("reviews","budget"):
            if key in cfg:
                cfg[key]=precise[key]
        if isinstance(cfg.get("common"),dict) and "gpu_hour_cost" in cfg["common"]:
            cfg["common"]["gpu_hour_cost"]=precise["common"]["gpu_hour_cost"]
        if isinstance(cfg.get("common"),dict) and "slo" in cfg["common"]:
            cfg["common"]["slo"] = precise["common"]["slo"]
    return cfg


def save(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False, default=str)+'\n', encoding='utf-8')


def assign(obj, axis, value):
    parts = axis.split('.')
    for field in parts[:-1]:
        if isinstance(obj, list):
            if not field.isdecimal() or int(field) >= len(obj):
                raise ValueError('bad grid index '+axis)
            obj = obj[int(field)]
        else:
            obj = obj[field]
    if not isinstance(obj, dict):
        raise ValueError('grid axis must end at an object field: '+axis)
    obj[parts[-1]] = value


def expand(config, base):
    common = {k: v for k, v in config.items() if k not in GLOBAL}
    cases = config.get('cases', [{}])
    if not isinstance(cases, list) or not cases:
        raise ValueError('cases must be a nonempty JSON array')
    for case in cases:
        if not isinstance(case, dict) or GLOBAL.intersection(case):
            raise ValueError('cases may only override simulation options and grid')
        cell = common | case
        if isinstance(cell['pool'], str):
            cell['pool'] = load(base/cell['pool'])
        grid = cell.pop('grid', {})
        if not isinstance(grid, dict) or any(not isinstance(v, list) or not v for v in grid.values()):
            raise ValueError('grid requires nonempty arrays')
        for name in grid:
            if any(axis.startswith(name+'.') for axis in grid):
                raise ValueError('overlapping grid axis '+name)
        for values in product(*grid.values()):
            row = deepcopy(cell)
            for axis, value in zip(grid, values):
                assign(row, axis, deepcopy(value))
            yield row


def layout(kind, pool, fees):
    if not isinstance(pool, dict):
        raise ValueError('pool requires a JSON object or configuration file')
    if kind == 'cluster':
        rows = cluster.pool(pool)
        if any(not (1 <= b <= 2048 and b <= q <= 65536 and p > 0 and c >= 0)
               for b, q, p, c in rows):
            raise ValueError('invalid batch, budget, page count or chunk')
        return len(rows), sum(x[2] for x in rows), min(x[2] for x in rows)
    workers = []
    for name in ('prefill', 'decode'):
        group = []
        if not isinstance(pool[name], list):
            raise ValueError('expected PD worker arrays')
        for spec in pool[name]:
            if not isinstance(spec, dict):
                raise ValueError('expected PD worker objects')
            n = spec.pop('copies', 1)
            if type(n) is not int or not 1 <= n <= 1024:
                raise ValueError('copies must be in 1..1024')
            group.extend([spec]*n)
        if not 1 <= len(group) <= 1024:
            raise ValueError('PD pools require 1..1024 workers')
        pool[name] = group
        workers += group
    def pages(w):
        if fees and 'kv_mib_per_gpu' in w:
            return w['kv_mib_per_gpu']//2
        return w['pages']
    return len(workers), sum(map(pages, workers)), tuple(max(map(pages, pool[k])) for k in ('prefill', 'decode'))


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def arguments(row, base, trace, cfg, directory):
    kind = row['kind']
    if kind not in OPTIONS:
        raise ValueError('kind must be cluster or pd')
    unknown = set(row)-set(OPTIONS[kind])-{'kind', 'model', 'pool', 'gpu_hour_cost'}
    if unknown:
        raise ValueError('unknown configuration fields '+str(sorted(unknown)))
    parser = Parser()
    module = cluster if kind == 'cluster' else pd
    module.arguments(parser.add_subparsers())
    args = [kind, str(trace), '--config', str(cfg), '--out', str(directory), '--requests']
    for k in OPTIONS[kind]:
        if k not in row:
            continue
        value = row[k]
        flag = '--'+k.replace('_', '-')
        if k == 'events' or (kind == 'cluster' and k == 'routes'):
            if type(value) is not bool:
                raise ValueError(k+' must be boolean')
            if value:
                args.append(flag)
        elif k in ('assignments', 'interaction', 'routes'):
            args.extend([flag, str(base/value)])
        else:
            args.extend([flag, str(value)])
    if kind=='cluster' and row.get('engine') in cluster.PLANE:
        raise ValueError('use cluster directly for compressed trajectory enumeration')
    model = row.get('model', 'position')
    if model == 'rtx4090' and kind == 'cluster':
        args += ['--profile', str(ROOT/'profiles/rtx4090-qwen3-8b.bin')]
    elif model in ('position', 'stages') and kind == 'cluster':
        args += ['--clock', model]
    elif isinstance(model, dict) and set(model) == {'profile'} and kind == 'cluster':
        args += ['--profile', str(base/model['profile'])]
    elif isinstance(model, dict) and set(model)-{'mode'} == {'fees'}:
        args += ['--fees', str(base/model['fees']), '--fees-mode', model.get('mode', 'memo')]
    elif model != 'position':
        raise ValueError('unsupported model for '+kind)
    return module, parser.parse_args(args)


class ClusterLengths(array):
    """Packed output lengths plus one bit per request for the bundled 2048-token model."""

    def __new__(cls):
        return super().__new__(cls, 'I')

    def __init__(self):
        self.outside = bytearray()
        self.oversize = 0
        self.longest = 0
        self.first = None

    def record(self, prompt, output):
        i = len(self)
        self.append(output)
        if i % 8 == 0:
            self.outside.append(0)
        total = prompt + output
        if total > self.longest:
            self.longest = total
        if total > 2048:
            self.outside[i // 8] |= 1 << (i % 8)
            self.oversize += 1
            if self.first is None:
                self.first = i


def lengths(path, *, cluster_lengths=None):
    """Output lengths in input ID order, including stop_after truncation."""
    outputs = cluster_lengths if cluster_lengths is not None else array('I')
    prefill = decode = 0
    if path.suffix != '.kvt':
        with path.open(encoding='utf-8-sig', newline='') as f:
            for r in csv.DictReader(f):
                n = int(r['output_length'])
                outputs.append(min(n, int(r['stop_after'])) if r.get('stop_after') else n)
                p = int(r['input_length'])
                prefill = max(prefill, p)
                if outputs[-1] > 1:
                    decode = max(decode, p+outputs[-1]-1)
        return outputs, ((prefill+15)//16, (decode+15)//16)
    with path.open('rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        widths, = struct.unpack_from('<i', data, 12)
        pos = 16+4*widths
        count, = struct.unpack_from('<i', data, pos)
        pos += 4
        drop = 0
        for index in range(count):
            p, output, tree, edges, runs = struct.unpack_from('<iiiii', data, pos+8)
            if tree >= 0 or edges:
                raise ValueError('external requests required')
            if cluster_lengths is None:
                outputs.append(output)
            else:
                outputs.record(p, output)
            prefill = max(prefill, p)
            if output > 1:
                decode = max(decode, p+output-1)
            pos += 28+4*runs
            if index % 65536 == 65535 and hasattr(mmap, 'MADV_DONTNEED'):
                aligned = pos // mmap.PAGESIZE * mmap.PAGESIZE
                data.madvise(mmap.MADV_DONTNEED, drop, aligned-drop)
                drop = aligned
    return outputs, ((prefill+15)//16, (decode+15)//16)


def prepare_cluster(trace, apc, out, *, first_send_ns=0, inspect_native=False):
    """Collect the output lengths during shared KVT inspection. Private files use native inspection."""
    if inspect_native and trace.suffix == ".kvt":
        mask = out/"outside2048.bits"
        meta = cluster.native([cluster.CORE.with_name('servefold-cluster'),"--inspect22",trace,mask])[0]
        if meta is not None:
            if meta["tree_rows"] or (apc and meta["apc"] != int(apc!="off")):
                raise ValueError("expected external rows with matching APC")
            domain = SimpleNamespace(longest=meta.pop("longest_total"), first=meta.pop("first_id"),
                                     oversize=meta.pop("outside"), mask=mask, size=meta.pop("mask_bytes"))
            return trace, meta, domain
    outputs = ClusterLengths()
    src, meta = cluster.prepare(SimpleNamespace(trace=trace, apc=apc, out=out),
                                output_lengths=outputs, first_send_ns=first_send_ns)
    if not outputs:
        lengths(src, cluster_lengths=outputs)
    return src, meta, outputs


def thresholds(slo):
    if not isinstance(slo, dict):
        raise ValueError('slo must be a JSON object')
    valid = {name+'_ms' for name in LATENCIES}
    valid.update(f'p{p}_{name}_ms' for name in LATENCIES for p in PERCENTILES)
    if set(slo)-valid-{'min_rate', 'min_tokens_s'}:
        raise ValueError('unknown SLO field')
    limits = {k: Fraction(str(v)) for k, v in slo.items()}
    if any(v < 0 for v in limits.values()) or limits.get('min_rate', 1) > 1:
        raise ValueError('SLO bounds must be nonnegative and min_rate in [0,1]')
    return {k[:-3]: v*1000000 for k, v in limits.items() if k.endswith('_ms')}, \
        limits.get('min_rate', 1), limits.get('min_tokens_s', 0)


def measure(info, kind, path, outputs, slo, workers, gpus, price):
    start = time.perf_counter()
    with ExitStack() as files:
        samples = [Ranks(files, path.parent, width) for width in (8, 8, 13)]
        metrics = _measure(info, kind, path, outputs, slo, workers, gpus, price, samples)
        analysis = dict(method="exact-nearest-rank", elapsed_s=time.perf_counter()-start,
                        rows=len(outputs), lengths_bytes=outputs.itemsize*len(outputs),
                        seen_bytes=len(outputs), requests_bytes=path.stat().st_size,
                        spill_bytes=sum(s.count*s.width for s in samples if s.spool),
                        sorted_runs=[len(s.runs) for s in samples])
    if isinstance(outputs, ClusterLengths):
        analysis['length_mask_bytes'] = len(outputs.outside)
        if info.get('profile_sha256') == 'c98dc2c18f5ad3622d37b8fca8ee3c5b25b9cdbcd3419f6720ec03c9b91d1a2d':
            mask = path.parent/'outside2048.bits'
            mask.write_bytes(outputs.outside)
            analysis['length_domain'] = dict(
                profile='rtx4090-qwen3-8b', limit=2048, longest=outputs.longest, rows=len(outputs),
                outside=outputs.oversize, first_id=outputs.first, mask_sha256=digest(mask),
                criterion='prompt + effective output', batch_coverage='unknown')
    save(path.parent/'analysis.json', analysis)
    return metrics


def _measure(info, kind, path, outputs, slo, workers, gpus, price, samples):
    bounds = slo[0]
    stats = info['rows'][0] if kind == 'cluster' else info['native']
    n = len(outputs)
    seen = bytearray(n)
    ttft, e2e, tpot = samples
    ttft_max = bounds.get('ttft', 2**63)
    e2e_max = bounds.get('e2e', 2**63)
    tpot_max = bounds.get('tpot')
    first, last, good = 2**63, 0, 0
    with path.open(newline='') as f:
        rows = csv.reader(f)
        header = next(rows, [])
        rid, sent, emitted, finished = (header.index(k) for k in ('id', 'send', 'first', 'finish'))
        for r in rows:
            i = int(r[rid])
            if not 0 <= i < n or seen[i]:
                raise ValueError('invalid or repeated completion ID')
            seen[i] = 1
            send, token, end = int(r[sent]), int(r[emitted]), int(r[finished])
            if not 0 <= send <= token <= end < 2**63:
                raise ValueError(f'invalid completion times for id {i}')
            first, last = min(first, send), max(last, end)
            ttft.append(token-send)
            e2e.append(end-send)
            ok = token-send <= ttft_max and end-send <= e2e_max
            if outputs[i] > 1:
                den = outputs[i]-1
                tpot.append(tpot_key(end-token, den))
                if tpot_max is not None:
                    ok &= (end-token)*tpot_max.denominator <= den*tpot_max.numerator
            good += ok
    if not n or ttft.count != n or stats['done'] != n or stats['delivered'] != sum(outputs):
        raise ValueError('incomplete service result')
    values = [s.nearest(PERCENTILES) for s in samples]
    values[2] = {k:fraction(v) if v is not None else None for k,v in values[2].items()}
    return summarize(stats,kind,n,slo,workers,gpus,price,last-first,good,tpot.count,values)


def summarize(stats,kind,n,slo,workers,gpus,price,span,good,tpot_count,values):
    bounds, min_rate, min_tokens = slo
    tokens = stats['delivered']
    feasible = good >= min_rate*n and (not min_tokens or (span > 0 and tokens*10**9 >= span*min_tokens))
    result = {}
    for name, series in zip(LATENCIES, values):
        for p, v in series.items():
            key = f'p{p}_{name}'
            if key in bounds:
                feasible &= v is not None and v <= bounds[key]
            result[key+'_ns'] = float(v) if isinstance(v, Fraction) else v
            if name == 'tpot':
                result[key+'_numerator_ns'] = v.numerator if v is not None else None
                result[key+'_denominator'] = v.denominator if v is not None else None
    if kind == 'pd':
        busy = sum(a['busy_ns'] for a in stats['prefill']+stats['decode'])
        hit, moved = stats['reuse_pages']*16, stats['link']['pages']
        result.update(network_pages=moved, network_busy_ns=stats['link']['busy_ns'],
                      delayed_reservations=stats['delayed_reservations'])
        for name in ('prefill', 'decode'):
            group = stats[name]
            result[name+'_workers'] = len(group)
            result[name+'_utilization'] = sum(a['busy_ns'] for a in group)/(span*len(group)) if span else None
    else:
        busy, hit = stats['busy_ns'], stats['hit_tokens']
        result.update(preempt=stats['preempt'], redo_tokens=stats['redo_tokens'],
                      network_pages=stats.get('copy_pages', 0))
        if 'tool_timeouts' in stats:
            result.update(tool_timeouts=stats['tool_timeouts'], copy_refused=stats['copy_refused'])
    gpu_ns = gpus*span
    result.update(requests=n, outputs=tokens, tpot_samples=tpot_count, finish_ns=span, busy_ns=busy,
                  requests_s=n*1e9/span if span else None, tokens_s=tokens*1e9/span if span else None,
                  utilization=busy/(workers*span) if span else None, hit_tokens=hit,
                  gpu_ns=gpu_ns, gpu_hours=gpu_ns/3.6e12, cost=float(price*gpu_ns/3600000000000),
                  slo_good=good, slo_rate=good/n, feasible=bool(feasible))
    return result


def selection(rows, objective):
    viable = [r for r in rows if r['feasible']]
    def amount(r):
        return r['gpu_ns']*Fraction(str(r['gpu_hour_cost']))
    def score(r):
        value = amount(r) if objective == 'cost' else r[objective]
        return value, r['gpus'], r['pages'], r['ordinal']
    def vector(r):
        return r['gpus'], r['pages'], amount(r), r['p90_ttft_ns'], r['p90_e2e_ns']
    def dominates(x, y):
        return x != y and all(a <= b for a, b in zip(x, y))
    front = []
    for r in viable:
        v = vector(r)
        if not any(dominates(u, v) for _, u in front):
            front = [(i, u) for i, u in front if not dominates(v, u)]
            front.append((r['ordinal'], v))
    return dict(decision='optimal' if viable else 'infeasible', objective=objective,
                cells=len(rows), feasible_count=len(viable), best=min(viable, key=score, default=None),
                pareto=[i for i, _ in front])


def cluster_metrics(args, outputs, slo, workers, gpus, price, prepared, exact, layout):
    cluster.run(args,prepared=prepared,exact=exact,layout=layout)
    info = load(args.out/'run.json')
    if exact is not None:
        result = measured(info,args.out,outputs,slo,workers,gpus,price)
    else:
        result = measure(info,'cluster',args.out/'requests.csv',outputs,slo,workers,gpus,price)
    return result,info['rows'][0]


def certified_metrics(cache, row, pool, args, outputs, slo, workers, gpus, price, ordinal, prepared,
                      exact, layout, summary_only):
    """The trace and SLO are fixed for this search. An integer pool is homogeneous."""
    limit = pool.get('affinity', 2147483647)
    if type(limit) is not int or not 0 <= limit <= 2147483647:
        raise ValueError('invalid affinity')
    key = {k:v for k,v in row.items() if k not in ('gpu_hour_cost','pool')}
    key['pool'] = {k:v for k,v in pool.items() if k not in ('instances','affinity')}
    group = cache.setdefault(json.dumps(key, sort_keys=True), [])
    for active, tight, spare, source, metrics in group:
        lo, hi = tight if active == workers else spare
        if workers < active or not lo <= limit <= hi:
            continue
        args.out.mkdir()
        save(args.out/'reuse.json', dict(source=source, records=None if summary_only else f'../{source:06d}/requests.csv',
                                        active=active, tight=tight, spare=spare))
        result = metrics.copy()
        span = metrics['finish_ns']
        gpu_ns = span*gpus
        result.update(reuse_of=source, gpu_ns=gpu_ns, gpu_hours=gpu_ns/3.6e12,
                      cost=float(price*gpu_ns/3600000000000),
                      utilization=metrics['busy_ns']/(workers*span) if span else None)
        return result
    result,stats = cluster_metrics(args,outputs,slo,workers,gpus,price,prepared,exact,layout)
    result.update(reuse_of=-1, actors_used=stats['actors_used'])
    group.append((stats['actors_used'], stats['tight'], stats['spare'], ordinal, result))
    return result


def native_limits(slo):
    # Times are integral except for TPOT. Never round a rational TPOT limit.
    bound = slo[0]
    top = 2**63-1
    tpot = min(bound.get("tpot",top), top)
    if tpot.numerator > top or tpot.denominator > top:
        return None
    return (min(int(bound.get("ttft",top)),top),min(int(bound.get("e2e",top)),top),
            tpot.numerator,tpot.denominator)


def measured(info, folder, lengths, slo, workers, gpus, price):
    start = time.perf_counter()
    raw = info["exact22"]
    ranks = raw["ranks"]
    n = info["input"]["requests"]
    values = [dict(zip(PERCENTILES,ranks[k],strict=True)) for k in LATENCIES]
    values[2] = {k:Fraction(*v) if v is not None else None for k,v in values[2].items()}
    metrics = summarize(info["rows"][0],"cluster",n,slo,workers,gpus,price,
                        ranks["last_finish_ns"]-ranks["first_send_ns"],raw["slo_good"],
                        ranks["tpot_samples"],values)
    path = folder/"requests.csv"
    packed = isinstance(lengths, ClusterLengths)
    analysis = dict(method="exact-nearest-rank-native",rows=n,ranks_bytes=raw["bytes"],
                    buffer_bytes=raw["table_bytes"],
                    lengths_bytes=4*n if packed else 0,seen_bytes=(n+7)//8 if raw["bytes"] else 0,
                    length_mask_bytes=len(lengths.outside) if packed else lengths.size,
                    requests_bytes=path.stat().st_size if path.exists() else 0,
                    spill_bytes=raw["spill_bytes"],spill_passes=raw["passes"],
                    sorted_runs=[0,0,0],native_s=info["native_s"])
    if info.get('profile_sha256') == 'c98dc2c18f5ad3622d37b8fca8ee3c5b25b9cdbcd3419f6720ec03c9b91d1a2d':
        mask = folder/'outside2048.bits'
        mask.write_bytes(lengths.outside if packed else lengths.mask.read_bytes())
        analysis['length_domain'] = dict(profile='rtx4090-qwen3-8b',limit=2048,longest=lengths.longest,
            rows=n,outside=lengths.oversize,first_id=lengths.first,mask_sha256=digest(mask),
            criterion='prompt + effective output',batch_coverage='unknown')
    analysis["elapsed_s"] = time.perf_counter()-start
    save(folder/"analysis.json",analysis)
    return metrics


def execute(config, trace, out, multiple, summary_only=False, analysis="auto"):
    start = time.perf_counter()
    base = Path.cwd()
    if isinstance(config, (str, Path)):
        path = Path(config).resolve()
        base = path.parent
        config = load_config(path)
    if not isinstance(config, dict):
        raise ValueError('expected a JSON object')
    if not multiple and ('grid' in config or 'cases' in config):
        raise ValueError('use search for grid or cases')
    objective = config.get('objective', 'gpus')
    maximum = config.get('max_gpus', 2**63)
    if objective not in ('gpus', 'pages', 'cost') or type(maximum) is not int or maximum < 1:
        raise ValueError('expected objective gpus, pages or cost and positive max_gpus')
    slo = thresholds(config.get('slo', {}))
    if analysis not in ("auto","csv","resident","buffer","archive","bounded","inplace"):
        raise ValueError("expected analysis auto, csv, resident, buffer, archive, inplace or bounded")
    if multiple and analysis=="archive":
        raise ValueError("use simulate for an archived cell")
    limits = None if analysis=="csv" else native_limits(slo)
    measurement_layout = "compact" if analysis=="auto" else analysis
    trace = Path(trace).resolve() if trace else base/config['trace']
    out = Path(out).resolve() if out else base/config['out']
    reading = time.perf_counter()
    trace_hash = digest(trace)
    hash_s = time.perf_counter() - reading
    input_s = 0
    out.mkdir(parents=True)
    save(out/'config.json', config)
    prepared, rows, certificates = {}, [], {}
    for ordinal, row in enumerate(expand(config, base)):
        label = f'{ordinal:06d}'
        folder, cfg = out/label, out/(label+'.pool.json')
        kind, pool = row['kind'], row['pool']
        module, a = arguments(row, base, trace, cfg, folder)
        exact = limits if kind=="cluster" else None
        if exact is not None:
            a.requests = not summary_only
        if analysis in ("buffer","archive","bounded","inplace") and exact is None:
            raise ValueError(f"{analysis} requires cluster cells and int64 SLO ratios")
        workers, pages, capacity = layout(kind, pool, a.fees)
        tp = 2 if a.fees else 1
        gpus = workers*tp
        price = Fraction(str(row.get('gpu_hour_cost', 1)))
        if price < 0:
            raise ValueError('negative GPU price')
        save(cfg, pool)
        rec = dict(ordinal=ordinal, kind=kind, workers=workers, tp=tp, gpus=gpus, pages=pages,
                   model='aisim' if a.fees else 'profile' if isinstance(row.get('model'), dict)
                   else row.get('model', 'position'), gpu_hour_cost=row.get('gpu_hour_cost', 1),
                   route=a.route if kind == 'cluster' else pool['route'],
                   engine=a.engine or ('step' if a.fees else 'span'), status='complete', feasible=False)
        if gpus > maximum:
            rec['status'] = 'gpu_limit'
        else:
            # Cache one normalized input per APC setting. PD retains the raw time origin.
            key = ('cluster', a.apc) if kind == 'cluster' else ('pd', None)
            if key not in prepared:
                reading = time.perf_counter()
                if kind == 'cluster':
                    temp = out/('input-'+str(a.apc))
                    temp.mkdir()
                    src, meta, outputs = prepare_cluster(trace, a.apc, temp,inspect_native=exact is not None)
                    validated = (src, meta, trace_hash if src == trace else digest(src))
                    prepared[key] = src, outputs, meta['min_pages'], validated
                else:
                    prepared[key] = trace, *lengths(trace), None
                input_s += time.perf_counter() - reading
            a.trace, outputs, need, validated = prepared[key]
            if (capacity < need if kind == 'cluster' else any(x < y for x, y in zip(capacity, need))):
                rec['status'] = 'insufficient_pages'
            elif kind=='cluster' and a.engine=='kv-frontier' and type(pool['instances']) is int:
                rec.update(certified_metrics(certificates, row, pool, a, outputs, slo, workers, gpus, price,
                                             ordinal, validated, exact, measurement_layout, summary_only))
            elif kind=="cluster":
                result,_ = cluster_metrics(a,outputs,slo,workers,gpus,price,validated,exact,measurement_layout)
                rec.update(result)
            else:
                info = module.run(a)
                rec.update(measure(info, kind, folder/'requests.csv', outputs, slo, workers, gpus, price))
        if summary_only and exact is None and rec['status']=='complete' and rec.get("reuse_of",-1)<0:
            # The native measurement file was created exclusively inside this new cell.
            # Its full write, read and size remain in the end-to-end accounting.
            (folder/'requests.csv').unlink()
        if kind == 'cluster':
            if a.engine in cluster.GATED:
                rec['affinity'] = pool.get('affinity',2147483647)
            if a.engine=='kv-price':
                rec['price'] = pool['price']
            settings = cluster.pool(pool)
            for name, col in zip(('batch', 'budget', 'pages_per_worker', 'chunk'), zip(*settings)):
                rec[name] = col[0] if len(set(col)) == 1 else None
            rec.update(admission=a.admission, apc=a.apc, period_ns=a.period_ns, delay_ns=a.delay_ns)
        if a.fees:
            rec.update(fees_mode=a.fees_mode, fees=str(a.fees))
            if 'network_pages' in rec:
                rec['network_bytes'] = rec['network_pages']*4194304
        if rec['status'] != 'complete':
            folder.mkdir()
        save(folder/'config.json', row)
        save(folder/'metrics.json', rec)
        if analysis=="archive" and rec["status"]=="complete":
            from recheck22 import seal
            seal(folder,trace_hash,rec["requests"])
        rows.append(rec)
    with (out/'surface.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)
    summary = selection(rows, objective)
    save(out/'preparation.json', dict(input_s=input_s+hash_s, trace_digest_s=hash_s,
                                      normalized_inputs=len(prepared), source_bytes=trace.stat().st_size))
    summary.update(trace=str(trace), trace_sha256=trace_hash, surface=str(out/'surface.csv'),
                   elapsed_s=time.perf_counter()-start)
    if not multiple:
        summary['metrics'] = rows[0]
    if summary_only:
        summary['retention'] = 'latencies' if analysis=="archive" else 'summary'
    save(out/'summary.json', summary)
    return summary


def simulate(config, trace=None, out=None, *, summary_only=False, analysis="auto"):
    """Run one cluster or PD configuration, returning metrics and its SLO decision."""
    return execute(config, trace, out, False, summary_only, analysis)


def search(config, trace=None, out=None, *, summary_only=False, analysis="auto"):
    """Evaluate the complete conditional grid and return its minimum and Pareto set."""
    return execute(config, trace, out, True, summary_only, analysis)


def cli(action, argv):
    parser = argparse.ArgumentParser(prog='servefold '+action, description=__doc__)
    parser.add_argument('--config', type=Path, required=True, help='JSON file, see docs/api18.md')
    parser.add_argument('--trace', type=Path, help='override configured CSV or external KVT1')
    parser.add_argument('--out', type=Path, help='override configured new output directory')
    parser.add_argument('--summary-only', action='store_true',
                        help='retain exact metrics without a per-request CSV')
    options=("auto","csv","resident","buffer","bounded","inplace")
    parser.add_argument('--analysis', choices=options+(("archive",) if action=="simulate" else ()), default="auto",
                        help="cluster statistics: auto, csv, resident, buffer, inplace, bounded via disk, or archive for recheck")
    args = parser.parse_args(argv)
    try:
        print(json.dumps((simulate if action == 'simulate' else search)(**vars(args))))
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, struct.error) as exc:
        parser.error(str(exc))
