"""Extract public WEKA rows as AgentX JSONL. No execution, converted prompts or timings."""
import argparse
import hashlib
import json
from pathlib import Path

KNOWN = (0, 22, 10, 25)
ADDED = (1, 3, 4, 15, 19, 24, 29)


def extract(shard, out, rows):
    import pyarrow.parquet as pq
    if not rows or min(rows) < 0 or len(set(rows)) != len(rows):
        raise ValueError('expected distinct nonnegative row numbers')
    out.mkdir()
    index = {}
    batches = pq.ParquetFile(shard).iter_batches(batch_size=1, use_threads=False)
    for i, batch in enumerate(batches):
        if i not in rows:
            continue
        tree = batch.to_pylist()[0]
        tree['requests'] = [json.loads(item) for item in tree['requests']]
        raw = (json.dumps(tree, separators=(',', ':')) + '\n').encode()
        (out / f'{i}.jsonl').write_bytes(raw)
        index[i] = dict(row=i, sha256=hashlib.sha256(raw).hexdigest(), play=tree['id'])
        if len(index) == len(rows):
            (out / 'index.json').write_text(json.dumps([index[n] for n in rows], indent=2) + '\n')
            return
    raise ValueError(f'absent rows {set(rows) - index.keys()}')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('shard', type=Path)
    p.add_argument('out', type=Path)
    p.add_argument('--rows', type=int, nargs='+', default=KNOWN+ADDED)
    args = p.parse_args()
    extract(args.shard, args.out, args.rows)
