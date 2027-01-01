"""Independent replay from one WEKA tree. No ServeFold output feeds AISim or vice versa."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'external'))
from weka import graph, schedule

SHARD = 'a43030c854cc1d64555cd4b0470a0a17ade163547467189f54b6513fe3a3dceb'
MS = 10**6


def original(raw, index):
    import pyarrow.parquet as pq
    with raw.open('rb') as src:
        digest = hashlib.sha256()
        for chunk in iter(lambda: src.read(1024**2), b''):
            digest.update(chunk)
    if digest.hexdigest() != SHARD:
        raise ValueError('expected the pinned 0003.parquet shard')
    batches = pq.ParquetFile(raw).iter_batches(batch_size=1, use_threads=False)
    tree = next(b for i, b in enumerate(batches) if i == index).to_pylist()[0]
    tree['requests'] = [json.loads(x) for x in tree['requests']]
    return tree


def live(tree, np, nd, apc, grouped=False):
    rows = []
    labels = {}
    for r in schedule(graph(tree)):
        keys = []
        if apc:
            for scope, part in [(None, r.hashes[:r.shared]), (r.stream, r.hashes[r.shared:])]:
                if grouped:
                    keys.extend(labels.setdefault((scope, h), 4*len(labels)) for h in part)
                    continue
                for h in part:
                    label = (scope, h)
                    group = labels.get(label)
                    if group is None:
                        k = 4 * len(labels)
                        group = labels[label] = (k, k+1, k+2, k+3)
                    keys.extend(group)
        rows.append(dict(id=r.name, p=r.p, d=r.d, floor_ns=r.release * MS, keys=keys,
                         parents=[dict(id=p.name, lag_ns=lag * MS) for p, lag in r.delay.items()]))
    result = dict(schema='ServeFold.live24/1', source='WEKA AgentX ' + tree['id'],
                p=[[32768, 1, 8*MS, 0, 4096, 4096]] * np, d=[[32768, 1, 8*MS, 0]] * nd,
                wire=dict(page_bytes=16384, ns_per_page=16384), route='least',
                slo=dict(ttft_ns=128*MS, e2e_ns=8192*MS), requests=rows)
    if grouped:
        result['key_pages'] = 4
    return result


def replay(c, trace, apc, weka):
    # This is AISim's Replay JSON interface, with the original fixed rank model.
    from aisim_replay import config
    p = c['p'][0]
    d = c['d'][0]
    w = c['wire']
    assert all(x == p for x in c['p']) and all(x == d for x in c['d'])
    assert p[1] == d[1] and p[3] == d[3] == 0 and p[4] == p[5]
    assert w['page_bytes'] % 16 == 0 and not w.get('setup_ns', 0)
    job = config(str(trace), p[0], p[1], p[4], apc)
    s = job['spec']
    s['topology'] = dict(kind='disaggregated', handoff_latency_ms=0.,
                         **{role: dict(initial_workers=len(c[key]), startup_delay_ms=0.)
                            for role, key in [('prefill', 'p'), ('decode', 'd')]})
    engine = s['engine']
    rank = engine['rank']
    rank.update(kv_transfer_bandwidth=w['page_bytes'] / w['ns_per_page'],
                kv_transfer_bytes_per_token=w['page_bytes'] // 16,
                kv_transfer_timing_mode='destination_missing' if apc else 'full_prompt')
    rank['timing_model'].update(prefill_ms=p[2]/MS, decode_ms=d[2]/MS)
    s['engine'] = dict(prefill=engine, decode=dict(engine, rank=dict(rank, num_gpu_blocks=d[0])))
    if weka:
        job['traffic'].update(trace_format='weka', trace_block_size=64, agentic_lanes=1,
                              arrival_speedup_ratio=1.0, execution_model='Qwen/Qwen3-32B-FP8',
                              weka_client='agentx', weka_nested_timestamp_basis='absolute')
        job.update(capture_telemetry=False, telemetry_sample_interval_ms=10**9)
    return job


def capture(case, c, job):
    from aisim import _runtime
    (case / 'live.json').write_text(json.dumps(c))
    (case / 'job.json').write_text(json.dumps(job))
    raw = _runtime.run_replay_json(json.dumps(job))
    with gzip.open(case / 'result.json.gz', 'xt') as f:
        f.write(raw)
    reply = json.loads(raw)
    print(case.name, reply['completed_requests'], reply['duration_ms'], flush=True)


def agent(tree, folder, pools, apc):
    folder.mkdir()
    trace = folder / 'tree.jsonl'
    trace.write_text(json.dumps(tree, separators=(',', ':')) + '\n')
    for np, nd in pools:
        case = folder / f'p{np}d{nd}'
        case.mkdir()
        c = live(tree, np, nd, apc)
        capture(case, c, replay(c, trace, apc, True))


def isolated(c, folder):
    r, = c['requests']
    if set(r) != {'id', 'p', 'd'} or set(c) - {'schema','source','p','d','wire','requests'}:
        raise ValueError('isolated case expects a single private prompt at t=0')
    folder.mkdir()
    trace = folder / 'in.jsonl'
    trace.write_text(json.dumps(dict(request_id=r['id'], timestamp=0, input_length=r['p'],
                                     output_length=r['d'], hash_ids=list(range(1,(r['p']+15)//16+1)))) + '\n')
    capture(folder, c, replay(c, trace, False, False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path, help='0003.parquet with --tree, otherwise a private one-person config')
    parser.add_argument('out', type=Path)
    parser.add_argument('--tree', type=int)
    parser.add_argument('--upgrade', action='store_true')
    parser.add_argument('--private', action='store_true')
    a = parser.parse_args()
    if a.tree is None:
        isolated(json.loads(a.input.read_bytes()), a.out.resolve())
    else:
        pools = [(1,1), (2,1), (1,2)] if a.upgrade else [(1,1)]
        agent(original(a.input, a.tree), a.out.resolve(), pools, not a.private)
