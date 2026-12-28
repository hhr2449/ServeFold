"""Native clock boundaries, per-round differentials and memory accounting."""
import array
import csv
import json
import struct
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
out = Path(sys.argv[1]).resolve()
out.mkdir(parents=True)
exe = Path(sys.argv[2]).resolve() if len(sys.argv)>2 else root/'bin/servefold'
limit = 2**63-1
decode = 4+4097
engines = (2,1,110,120,121)
legacy = (0,31,51,57,58,71,73,82,85,93)
calls = 0


def profile(name, items):
    data = array.array('q', [0]*(decode+64*4096))
    for i,x in items.items():
        data[i] = x
    path = out/(name+'.bin')
    path.write_bytes(data.tobytes())
    return path


def trace(name, rows, shared=False):
    path = out/(name+'.kvt')
    with path.open('wb') as f:
        f.write(struct.pack('<4siii', b'KVT1', 1, 2*shared, int(shared)))
        if shared:
            f.write(struct.pack('<i',2))
        f.write(struct.pack('<i',len(rows)))
        for t,p,d in rows:
            f.write(struct.pack('<qiiiii',t,p,d,-1,0,int(shared)))
            if shared:
                f.write(struct.pack('<i',0))
    return path


def accounting(r):
    assert r['dynamic_bytes']==sum(r[k+'_bytes'] for k in ('request_state','request_index','cache_state','calendar'))
    assert r['accounted_bytes']==sum(r[k+'_bytes'] for k in ('dynamic','static_input','cache_index','work_buffer',
                                                            'stats','output_buffer','engine'))
    assert r['stats_bytes']>=r['rank_bytes']>=0


def run(mode, src, model, *, flags=(), batch=2, budget=4, aggregate=False, overflow=False, cutoff=limit):
    global calls
    prefix = '-' if aggregate else 'req'
    args = [exe,src,prefix,64,1,mode,batch,budget,1,0,int(not aggregate)]
    if model:
        args += [cutoff,cutoff,model]
    extra = ['--calendar=1','--wheel','--trim'] if mode==121 else []
    args = list(map(str,[*args,'--width=32768',*extra,*flags]))
    p = subprocess.run(args,cwd=out,capture_output=True,text=True,timeout=15)
    calls += 1
    if overflow:
        assert p.returncode==2 and 'time outside nonnegative int64' in p.stderr, (args,p)
        return
    assert p.returncode==0, (args,p)
    r = json.loads(p.stdout if aggregate else p.stderr)
    assert r['source_bytes']==src.stat().st_size
    accounting(r)
    if aggregate:
        assert r['output_bytes']==r['output_buffer_bytes']==0
        return r
    file = out/f'req.64.{mode}.csv'
    raw = file.read_bytes()
    assert len(raw)==r['output_bytes'] and r['output_buffer_bytes']>0
    with file.open() as f:
        rows = [list(map(int,row)) for row in list(csv.reader(f))[1:]]
    return (p.stdout,raw,rows,r)


def compare(modes,*args,**kwargs):
    events,raw,rows,ref = run(modes[0],*args,**kwargs)
    for m in modes[1:]:
        got,data,_,r = run(m,*args,**kwargs)
        assert got==events and data==raw,(args,m,events,got,raw,data)
        for k in ('sent','done','computed','virtual_ns','steps','p90_ttft','p90_e2e','preempt','hit'):
            assert r[k]==ref[k],(args,m,k,r[k],ref[k])
    return rows,ref


zero = profile('zero',{})
last = trace('last',[(0,1,1),(limit,1,9),(limit,1,3)])
rows,r = compare(engines+legacy,last,zero)
assert r['done']==3 and r['steps']==10 and r['virtual_ns']==r['idle_ns']==limit
assert rows[1][1:5]==rows[2][1:5]==[limit]*4
assert r['rank_bytes']==3*4*8+2*16
for m in engines:
    r = run(m,last,zero,aggregate=True)
    assert r['rank_bytes']==(2 if m>=120 else 4)*16

# After the second grant the price is zero. Another arrival at the end of
# that grant must be served even while earlier requests are still live.
plateau = profile('plateau',{decode+1:2})
rows,r = compare(engines+legacy,trace('plateau',[(limit-2,1,8),(limit,1,3)]),plateau)
assert rows[1][2]==limit and r['steps']==8
mixed = profile('mixed',{4+2:1})
rows,r = compare(engines+(71,73,85,93),trace('mixed',[(limit-2,80,1),(limit,76,1)]),
                 mixed,flags=('--chunk=2',))
assert r['steps']==40 and rows[1][2]==limit
# A full running batch can still read the population at an arrival.
rows,r = compare(engines,trace('feedback',[(limit-2,8,1),(limit,1,1)]),mixed,
                 batch=1,budget=2,flags=('--surge=2,4,4',))
assert r['steps']==4
rows,r = compare(engines,trace('shared',[(limit,33,3)]*3,True),zero,
                 budget=128)
assert r['hit']==64
d = run(121,out/'shared.kvt',zero,flags=('--direct16','--fair-chunk=2'),budget=128)
ref = run(2,out/'shared.kvt',zero,flags=('--fair-chunk=2',),budget=128)
assert d[:2]==ref[:2] and d[3]['cache_index_bytes']>0

# External arrival ties a DAG child. The next tree starts at that same
# boundary and adds an offset of zero. Exactly four real requests arrive.
dag = out/'dag.txt'
dag.write_text(f'-1 {limit} 1 2 0 0\n0 0 1 1 0 0\n0 0 1 1 1 1 {limit} 0\n1 0 1 1 0 0\n')
rows,r = compare((2,1,110,58),dag,zero)
assert [row[1] for row in rows]==[limit,0,limit,limit] and r['done']==4 and r['calendar_bytes']>0
cancel = out/'cancel.txt'
cancel.write_text(f'1 {limit}\n')
_,_,rows,r = run(1,last,zero,flags=('--cancel='+str(cancel),))
assert r['done']==2 and rows[1][4]==-1 and rows[1][-1]==limit

# A full-range elapsed time, equality at both limits, and irreversible
# failure one nanosecond below each inclusive limit.
huge = profile('huge',{4+1:limit})
one = trace('one',[(0,1,1)])
rows,r = compare(engines,one,huge)
assert r['p90_ttft']==r['p90_e2e']==limit
for m in (120,121):
    r = run(m,one,huge,aggregate=True,flags=('--rank-replay',))
    assert r['p90_ttft']==r['p90_e2e']==limit
    for key in ('first','end'):
        for x in (limit-1,limit):
            r = run(m,one,huge,aggregate=True,flags=('--verdict',f'--{key}-limit={x}'))
            assert r['pass']==(x==limit) and r['stats_bytes']==0

# No overflow at a speculative endpoint that is never committed.
fore = profile('fore',{decode+1:1,decode+3:limit})
rows,r = compare(engines,trace('fore',[(0,1,5),(1,1,3)]),fore)
assert r['virtual_ns']==1
# The finite window remains half-open and truncates an unfinished grant.
r = run(0,trace('cut',[(0,1,1),(4,1,1)]),huge,aggregate=True,cutoff=4)
assert r['sent']==1 and r['done']==0 and r['virtual_ns']==4

# Committing a duration or an absolute time above MAX must never wrap or
# saturate. Private-work lower bounds still return exact Python integers.
overflow_model = profile('overflow',{4+1:limit,0:1})
many = trace('many',[(0,1,8)])
overflow_jump = profile('jump',{decode+1:limit,decode+2:1})
for mode in engines:
    run(mode,one,overflow_model,aggregate=True,overflow=True)
    run(mode,last,None,aggregate=True,overflow=True)
    run(mode,many,overflow_jump,aggregate=True,overflow=True)
dag = out/'overflow-dag.txt'
dag.write_text(f'0 0 1 1 0 0\n0 0 1 1 1 0 {limit} 0\n')
run(110,dag,None,aggregate=True,overflow=True)
bound = trace('bounds',[(limit,1,1)])
ans = json.loads(subprocess.check_output([exe,'--bounds16',bound],input=b'1\n'))
assert ans['grants'][0][2]==limit+5040001 and ans['cut']==limit+40001
print(json.dumps(dict(runs=calls,bounds=1,status='passed')))
