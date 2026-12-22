"""Decision-log integrity, transactional replay and tie cases."""
import csv
import json
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
out = Path(sys.argv[1]).resolve()
out.mkdir(parents=True)
trace = root/'examples/requests.csv'
grid = root/'examples/small.json'
limits = ['--ttft-ms', '500', '--finish-s', '20']


def call(*args, error=None):
    p = subprocess.run([root/'servefold', *map(str,args)], capture_output=True, text=True)
    if error:
        assert p.returncode != 0 and error in p.stderr, (p.args,p.stderr)
        return
    assert p.returncode == 0, (p.args,p.stderr)
    return json.loads(p.stdout)


def search(dest, *args, error=None):
    return call('search', trace, '--grid', grid, '--out', dest, *args, error=error)


d = out/'resume'
assert search(d,'--seconds','0.000000001')['states']=={'pending':12}
assert call('pick', d/'surface.csv', *limits)['decision']=='unknown'
assert search(d,'--resume')['states']['reused']>0
log=d/'metrics.jsonl'
with log.open('ab') as f:
    f.write(b'{"partial":')
assert search(d,'--resume')['resumed']==12
assert call('pick', d/'surface.csv', *limits)['best']['ordinal']==0
search(d,'--resume','--engine','reference',error='resume needs')
log.write_bytes(log.read_bytes().replace(b'"done":64',b'"done":63',1))
search(d,'--resume',error='damaged checkpoint')

p=out/'requests'
search(p,'--requests')
(p/'requests_0.csv').write_bytes(b'')
search(p,'--requests','--resume',error='changed request dump')
with (p/'surface.csv').open() as f:
    rows=list(csv.DictReader(f))
rows[0]['done']='63'


def replace_surface():
    with (out/'edited.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)


replace_surface()
assert call('pick',out/'edited.csv',*limits)['decision']=='unknown'
rows[1]['experiment_id']='other'
replace_surface()
call('pick',out/'edited.csv',*limits,error='inconsistent surfaces')

spec=out/'cuts.json'
spec.write_text(json.dumps([dict(ordinal=i,pages=16384,batch=64,budget=2048,chunk=64,policy='fcfs')
                            for i in (99,4)]))
cut=out/'cut.csv'
cut.write_text('arrival_ns,input_length,output_length\n'+'0,1,3000\n'*256+'11000000000,1,1\n'*100)
for engine in ('auto','reference'):
    info=call('search',cut,'--grid',spec,'--out',out/engine,'--engine',engine,'--tiles','--requests')
    assert info['unique']==1 and info['candidates']==2
    row=json.loads((out/engine/'metrics.jsonl').read_text())
    if engine=='auto':
        assert row['rollbacks']==1 and row['fallback_reason']=='cut_overlap'
assert (out/'auto/requests_4.csv').read_bytes()==(out/'reference/requests_4.csv').read_bytes()

spec.write_text(json.dumps([dict(pages=2048,batch=b,budget=2048,chunk=k,policy=order)
                            for b in (64,32) for k in (0,64) for order in ('fcfs','decode_first')]))
shared=root/'examples/ouro.kvt'
params=['--grid',spec,'--workers',1,'--policy-reuse','--shared-width']
r=call('search',shared,*params,'--out',out/'shared')
assert r['states']['reused']>=2
for label,ttft in [('loose',10000000),('tight',1)]:
    limits=['--ttft-ms',ttft,'--drain-s',10000]
    oracle=call('pick',out/'shared/surface.csv',*limits)
    for mode,flags in [('due',[]),('issued',['--issued-only']),('reference',['--engine','reference'])]:
        d=call('ask',shared,*params,*limits,*flags,'--out',out/(label+mode))
        assert d['decision']==oracle['decision']
        assert (d['best'] or {}).get('ordinal')==(oracle['best'] or {}).get('ordinal')
print('deadline, resume, integrity, ordinal, rollback, policy and shared decisions passed')
