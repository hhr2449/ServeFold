"""Derive pinned ServeFold ablation inputs from local public source files."""
import argparse
import json
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / 'python'))
from workload import digest, inspect, pack_csv


def check(folder, manifest, names):
    for line in (HERE / manifest).read_text().splitlines():
        expected, name = line.split()
        if name in names:
            actual = digest(folder / name)
            if actual != expected:
                raise ValueError(f'{name} has SHA-256 {actual}, expected {expected}')
            print(actual, name, sep='  ')


def fine(raw, out):
    check(raw, 'SOURCES.sha256', ['fine.csv', 'held.csv'])
    for name in ('fine', 'held'):
        trace = out / f'{name}.kvt'
        summary = pack_csv(raw / f'{name}.csv', trace, 1)
        data = inspect(trace)
        print(name, summary, data)
        grid = [dict(pages=m * data['min_pages'], batch=b, budget=2048, chunk=k, policy='fcfs')
                for m in (1, 2, 4) for k in (64, 0) for b in (64, 32)]
        spec = out / f'{name}.json'
        spec.write_bytes(json.dumps(grid, indent=2).encode())
        check(out, 'SHA256SUMS', [trace.name, spec.name])


def chutes(raw, out):
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    check(raw, 'SOURCES.sha256', ['group0.bin', 'footer.bin'])
    # The selected column chunks retain their original offsets in the prefix.
    data = (raw / 'group0.bin').read_bytes() + (raw / 'footer.bin').read_bytes()
    source = pq.ParquetFile(pa.BufferReader(data))
    names = ['chute_id', 'started_at', 'completed_at', 'it', 'ot']
    group = source.read_row_group(0, columns=names, use_threads=False)
    model = '154ad01c-a431-5744-83c8-651215124360'
    calls = group.filter(pc.equal(group['chute_id'], model)).slice(0, 50000)
    if len(calls) != 50000:
        raise ValueError('insufficient calls for selected model')
    for column in ('started_at', 'completed_at'):
        if calls[column].type != pa.timestamp('us'):
            raise ValueError(f'expected microseconds in {column}')
    starts, ends = (calls[key].cast(pa.int64()).to_pylist()
                    for key in ('started_at', 'completed_at'))
    lengths = [calls[key].to_pylist() for key in ('it', 'ot')]
    rows = []
    for start, end, prompt, output in zip(starts, ends, *lengths):
        if end is None or end < start:
            continue
        if prompt is None or output is None or min(prompt, output) <= 0 or prompt + output > 262144:
            continue
        if not prompt.is_integer() or not output.is_integer():
            raise ValueError('non-integral token count')
        rows.append((start, int(prompt), int(output)))
    trace = out / 'chutes.kvt'
    with trace.open('wb') as f:
        f.write(struct.pack('<4siiii', b'KVT1', 1, 0, 0, len(rows)))
        for start, prompt, output in rows:
            f.write(struct.pack('<qiiiii', (start - rows[0][0]) * 1000, prompt, output, -1, 0, 0))
    print('chutes', inspect(trace))
    check(out, 'SHA256SUMS', [trace.name])


def frontier(raw, out):
    import numpy as np
    import pandas as pd
    from scipy.optimize import nnls

    check(raw, 'SOURCES.sha256', ['attention.csv', 'linear_op.csv'])
    attn = pd.read_csv(raw / 'attention.csv', low_memory=False)
    linear = pd.read_csv(raw / 'linear_op.csv').sort_values('num_tokens')
    even = attn[attn['mode'] == 'even']
    prefill = even[even.is_prefill]
    decode = even[~even.is_prefill]

    # All layer medians are in milliseconds. Embedding occurs once per batch.
    scale = 32 * 1e6
    token_count = prefill.total_tokens.to_numpy()
    features = np.column_stack((np.ones(len(prefill)), token_count, token_count * (token_count + 1) / 2))
    coeff, _ = nnls(features, prefill['time_stats.attn_prefill.median'].to_numpy() * scale)

    table = []
    for batch, group in decode.groupby('batch_size'):
        if batch != len(table) + 1:
            raise ValueError('decode batches must start at one and be consecutive')
        g = group.sort_values('kv_cache_size')
        table.append(np.interp(np.arange(4096), g.kv_cache_size,
                               g['time_stats.attn_decode.median'].to_numpy() * scale))
    table = np.stack(table)
    slope = np.median((table[:, 4095] - table[:, 2048]) / 2047 / np.arange(1, 65))

    common = sum(linear[c].to_numpy() * scale for c in linear
                 if c.endswith('.median') and '.emb.' not in c)
    common += linear['time_stats.emb.median'].to_numpy() * 1e6
    tokens = np.arange(4097)
    fixed = np.interp(tokens, linear.num_tokens, common)
    ordered = prefill.sort_values('total_tokens')
    fixed += np.interp(tokens, ordered.total_tokens,
                       ordered['time_stats.attn_kv_cache_save.median'].to_numpy() * scale)

    header = [coeff[0], coeff[1], coeff[2] * 1024, slope]
    print('profile', np.rint(header).astype(int).tolist(), fixed.shape, table.shape)
    with (out / 'profile.bin').open('wb') as f:
        for block in (header, fixed, table):
            f.write(np.rint(block).astype('<i8').tobytes())
    check(out, 'SHA256SUMS', ['profile.bin'])


if __name__ == '__main__':
    actions = dict(fine=fine, chutes=chutes, frontier=frontier)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset', choices=actions)
    parser.add_argument('raw', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    actions[args.dataset](args.raw, args.out)
