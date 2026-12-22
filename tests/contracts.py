"""Deterministic cross-engine cases. Run in a clean result directory."""
import csv
import json
from pathlib import Path
import struct
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
out = Path(sys.argv[1]).resolve()
out.mkdir(parents=True)


def invoke(*args):
    return json.loads(subprocess.check_output([root/'servefold', *map(str,args)], cwd=root))


def fixture(name, rows):
    path = out/(name+'.kvt')
    shared = any(r[-1] for r in rows)
    with path.open('wb') as f:
        f.write(struct.pack('<4siii', b'KVT1', 1, shared, shared))
        if shared:
            f.write(struct.pack('<i', 1))
        f.write(struct.pack('<i', len(rows)))
        for t,p,d,tree,after,prefix in rows:
            f.write(struct.pack('<qiiii', t,p,d,tree,len(after)))
            for j,delay in after:
                f.write(struct.pack('<iq', j,delay))
            f.write(struct.pack('<i', prefix))
            if prefix:
                f.write(struct.pack('<i', 0))
    return path


def case(name, trace, pages, *flags, engines=('auto','reference')):
    base = None
    for engine in engines:
        dest = out/(name+'-'+engine)
        m = invoke('run', trace, '--pages', pages, '--engine', engine, '--out', dest,
                   '--requests', *flags)['result']
        raw = (dest/'requests_0.csv').read_bytes()
        if base is None:
            base = raw
        assert base == raw, (name, engine)
        print(name, engine, m['n'], m['p90_ttft_ns'], m['preempt'], m['hit'])
    return list(csv.DictReader(raw.decode().splitlines())), m


two = out/'two.csv'
two.write_text('arrival_ns,input_length,output_length\n0,16,2\n0,32,2\n')
for apc, hit, computed in [('off',0,65),('on',16,49)]:
    rows, m = case('renew-'+apc, two, 3, '--batch',2,'--budget',64,'--apc',apc)
    assert tuple(map(int, (rows[1]['hit'],rows[1]['computed'],rows[1]['preempt']))) == (hit,computed,1)
dup = out/'pair.csv'
dup.write_text('arrival_ns,input_length,output_length\n0,17,1\n0,17,1\n')
for cap in (2,4):
    rows, m = case('release'+str(cap),dup,cap,'--batch',2,'--budget',64)
    assert (m['failed'], m['preempt'], m['peak_live']) == (int(cap==2),0,cap//2)
shared = fixture('share',[(0,16,1,-1,[],1),(6000000,17,1,-1,[],1)])
rows, m = case('publication',shared,2,'--batch',2,'--budget',64)
assert m['initial_hits']==16 and m['p90_ttft_ns']==5640136
tail = fixture('tail',[(0,p,1,-1,[],int(p>1)) for p in (16,1,1,17)])
assert case('lru',tail,2,'--batch',1,'--budget',64)[1]['initial_hits']==0
tree = fixture('tree',[(0,17,3,0,[(1,123)],1),(0,32,1,0,[],1),(0,16,1,1,[],0)])
rows, m = case('dependency',tree,4,'--lanes',1)
assert int(rows[1]['send'])==int(rows[0]['finish'])+123 and rows[2]['send']==rows[1]['finish']
pause = out/'pause.csv'
pause.write_text('arrival_ns,input_length,output_length\n0,80,2\n'+'0,1,8\n'*7)
case('pause',pause,128,'--batch',8,'--budget',16,'--chunk',8,'--epoch','5,10,8',
     engines=('reference','compact','mixed','segments','pause','auto'))
case('decode', 'examples/ouro.kvt',2048,'--policy','decode_first','--chunk',0)
case('epoch','examples/ouro.kvt',2048,'--epoch','16,512,256','--chunk',64)
case('static','examples/requests.csv',4096,'--chunk',64,
     engines=('reference','compact','span','segments','mixed','head','scan','pause','auto'))
grid = root/'examples/small.json'
thresholds = ('--ttft-ms',500,'--finish-s',20)
answers = []
for engine in ('auto','reference'):
    surface = out/engine
    invoke('search','examples/requests.csv','--grid',grid,'--engine',engine,'--workers',2,'--out',surface)
    answers.append(invoke('pick',surface/'surface.csv',*thresholds))
answers.append(invoke('ask','examples/requests.csv','--grid',grid,*thresholds,'--out',out/'ask'))
assert all(a['decision']=='optimal' for a in answers)
assert len({a['best']['ordinal'] for a in answers})==1
print('consistent recommendation', answers[0]['best']['ordinal'])
