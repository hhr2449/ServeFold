"""Prepare the six pinned public WEKA trees for windows24 and plan24 without simulation."""
from pathlib import Path
import json
import sys
from windows24 import TREES, sha
SOURCES = {**TREES,10:'e6f685d1ef0deca0bbacfce47b8db40ab3c86111a5b9996ca7bdce8b38afc287',
           25:'ecc3f60c99054e8acc721892df532223ca516cb214561e1c2c9e20aaae2d6207'}


def prepare(raw, out):
    import pyarrow.parquet as pq
    out.mkdir()
    batches=pq.ParquetFile(raw).iter_batches(batch_size=1,use_threads=False)
    found=set()
    for i,batch in enumerate(batches):
        if i not in SOURCES:
            continue
        tree=batch.to_pylist()[0]
        tree['requests']=[json.loads(x) for x in tree['requests']]
        data=(json.dumps(tree,separators=(',',':'))+'\n').encode()
        if sha(data)!=SOURCES[i]:
            raise ValueError(f'wrong input for tree {i}')
        (out/f'{i}.jsonl').write_bytes(data)
        found.add(i)
        if found==SOURCES.keys():
            return
    raise ValueError('incomplete WEKA shard')


if __name__=='__main__':
    prepare(*map(Path,sys.argv[1:]))
