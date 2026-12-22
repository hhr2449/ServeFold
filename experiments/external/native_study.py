"""Run only named external tasks. An AISim process and a BLIS Replay own complete workflows."""
import json
from pathlib import Path
import sys

from native_tools import run


def case(base, name, width, budget):
    dest = base/f'{name}-{width}'
    dest.mkdir()
    run('blis',name,dest/'blis',0,width,budget,0)
    result = json.loads((dest/'blis/process.stdout').read_text())
    meta = result['reports']['kernel']['colocated']['memory']
    assert meta['block_size_tokens']==16 and meta['kv_blocks']+1==meta['num_gpu_blocks']
    pages = meta['kv_blocks']
    print(name, width, budget, pages, len(result['request_rows']), flush=True)
    run('aisim',name,dest/'aisim',pages,width,budget,0)
    run('differential',name,dest/'sf',pages,width,budget,0)


def diagnostics(base):
    specs = {
        'low': (128,4,32),
        'pressure': (3,2,32),
        'victim': (2,1,32),
        'pressure4': (4,2,32),
        'pressure5': (5,2,32),
    }
    for name, (blocks,width,budget) in specs.items():
        src = 'pressure' if name.startswith('pressure') else name
        dest = base/name
        dest.mkdir()
        print(name, blocks, flush=True)
        for tool in ('aisim','differential'):
            run(tool,src,dest/tool,blocks,width,budget,1)


if __name__=='__main__':
    out = Path(sys.argv[1])
    out.mkdir()
    if sys.argv[2]=='diagnostics':
        diagnostics(out)
    else:
        for name in ('azure64','azureburst'):
            for width in (16,64):
                case(out,name,width,2048)
