"""Exact decision contracts, resident sessions and grant-certificate checks."""
import itertools
import array
import struct
import json
from pathlib import Path
import random
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'python'))
from engine import MEASURES

out=Path(sys.argv[1]).resolve()
out.mkdir(parents=True)
rng=random.Random(161203)
grid=out/'grid.json'
cells=[dict(pages=p,batch=b,budget=q,chunk=k,policy=policy)
       for p,b,q,k,policy in itertools.product([10,13,24,128],[2,4,8,16],[16,32,51,78,134],[0,1,4,16,32,51,78,128],['fcfs','decode_first'])]
grid.write_text(json.dumps(cells))


def run(*args):
    proc=subprocess.run(list(map(str,args)),cwd=out,capture_output=True,timeout=180)
    if proc.returncode:
        raise ValueError((args,proc.stderr[-1024:]))
    return json.loads(proc.stdout)


def compare(i):
    shared=i%3!=0
    src=out/f'{i}.txt'
    with src.open('w') as f:
        t=0
        for j in range(40):
            p=rng.randint(1,93)
            d=rng.randint(1,40)
            keys=[rng.randrange(2) for _ in range((p+d-1)//16)] if shared else []
            print(-1,t,p,d,0,len(keys),*keys,file=f)
            t+=rng.choice([0,1000000,20000000,250000000 if i%2 else 0])
    trace=out/f'{i}.kvt'
    cli=root/'servefold'
    run(root/'bin/servefold','--pack',src,trace,1)
    flags=['--grid',grid]
    if i%2:flags+=['--reclaim','head','--clock','stages']
    if i%5==2:flags+=['--admission','known']
    base=None
    for engine in ['reference','adaptive']:
        dest=out/f'{i}-{engine}'
        opts=['--grant-reuse'] if engine=='adaptive' else []
        if opts and i%4!=3:opts+=['--policy-reuse']
        if opts and not shared:opts+=['--resident']
        cmd=[cli,'search',trace,'--engine',engine,'--out',dest,*flags,*opts]
        meta=run(*cmd)
        rows={x['ordinal']:x for x in map(json.loads,(dest/'metrics.jsonl').read_text().splitlines())}
        if base is None:
            base=rows
        else:
            assert len(rows)==len(base)==len(cells)
            assert meta['launches']==1
            for o,r in rows.items():
                for k in MEASURES:
                    assert r[k]==base[o][k],(i,k,r,base[o])
            if i==0:
                assert run(*cmd,'--resume')['executed']==meta['executed']
                query=['--ttft-ms','250','--drain-s','50']
                pick=run(cli,'pick',dest/'surface.csv',*query)
                ask=run(cli,'ask',trace,'--engine','adaptive','--out',out/'ask',*flags,*opts,*query)
                assert pick['decision']==ask['decision']
                if pick['best']:assert pick['best']['ordinal']==ask['best']['ordinal']
                prefix=out/'prefix'
                cmd=[cli,'ask',trace,'--engine','adaptive','--out',prefix,*flags,*opts,
                     '--ttft-ms','0','--drain-s','50','--no-bound']
                assert run(*cmd)['decision']=='infeasible'
                rejects=list(map(json.loads,(prefix/'metrics.jsonl').read_text().splitlines()))
                assert any(x['reason']=='rejected_prefix' for x in rejects)
                assert run(*cmd,'--resume')['resumed']==len(cells)
            reused=[r for r in rows.values() if r['status']=='reused']
            print(json.dumps(dict(case=i,shared=shared,flags=list(map(str,flags)),n=len(rows),reused=len(reused),
                                  changed={k:sum(r[k]!=rows[r['source']][k] for r in reused) for k in ['batch','budget','chunk','pages','policy']})),flush=True)
    for admission in ['align','slack']:
        reference=None
        for mode in ['physical','adaptive']:
            dest=out/f'{i}-{admission}-{mode}'
            local=['--local-decode'] if mode=='adaptive' else []
            run(cli,'run',trace,'--pages',12,'--batch',16,'--budget',51,'--chunk',16,
                '--admission',admission,'--engine',mode,'--out',dest,*local)
            metric=json.loads((dest/'metrics.jsonl').read_text())
            values=[metric[k] for k in MEASURES]
            if reference is None:
                reference=values
            else:
                assert values==reference,(i,admission,reference,values)
    sample=base[513]
    args=[trace,'--pages',sample['pages'],'--batch',sample['batch'],'--budget',sample['budget'],
          '--chunk',sample['chunk'],'--policy',sample['policy'],'--engine','stream',*flags[2:]]
    for j,dt in enumerate([0,-1]):
        result=run(cli,'judge',*args,'--ttft-ms',format((sample['p90_ttft_ns']+dt)/1e6,'.6f'),
                   '--drain-s',format(sample['drain_ns']/1e9,'.9f'),'--out',out/f'{i}-judge{j}')
        assert result['pass']==(dt==0)


tiny=out/'near.csv'
tiny.write_text('timestamp,input_length,output_length\n0,1,1\n')
near=run(root/'servefold','judge',tiny,'--pages',1,'--finish-s',1,
         '--ttft-ms','5.040000999999999999999999999999999999','--out',out/'near')
assert not near['pass'] and near['limits_ns'][0]==5040000

# A zero-cost decode immediately after an arrival boundary must not
# hide the timestamp that releases a second request.
prof=array.array('q',[0]*(4+4097+64*4096))
prof[0],prof[6],prof[4+4097+1]=1,3,1
(out/'plateau.bin').write_bytes(prof.tobytes())
with (out/'plateau.kvt').open('wb') as f:
    f.write(struct.pack('<4siiii',b'KVT1',1,0,0,2))
    for t,d in ((0,4),(2,2)):
        f.write(struct.pack('<qiiiii',t,1,d,-1,0,0))
for mode in (1,2,71,73,110,120,121):
    m=run(root/'bin/servefold','plateau.kvt','-',2,1,mode,2,2,1,0,0,2**63-1,2**63-1,'plateau.bin','--width=32768')
    assert (m['virtual_ns'],m['steps'])==(9,4),(mode,m)
# A hypothetical width-one profile can exceed int64 before a real
# arrival makes the costly context entry unreachable.
for index,rows,addr,charge,expected in [
        (0,[(0,4096,131072)],3,800000000,6871895244800000000),
        (1,[(0,1,131072),(2,1,131070)],4+4097+4095,10**14,131072)]:
    prof=array.array('q',[0]*(4+4097+64*4096))
    if index:
        prof[5]=prof[6]=1
    prof[addr]=charge
    (out/'long.bin').write_bytes(prof.tobytes())
    with (out/'long.kvt').open('wb') as f:
        f.write(struct.pack('<4siiii',b'KVT1',1,0,0,len(rows)))
        for t,p,d in rows:
            f.write(struct.pack('<qiiiii',t,p,d,-1,0,0))
    for mode in (2,120,121):
        extra=['--calendar=1','--wheel','--trim'] if mode==121 else []
        m=run(root/'bin/servefold','long.kvt','-',16384,1,mode,len(rows),4096,1,0,0,
              2**63-1,2**63-1,'long.bin',*extra)
        assert m['virtual_ns']==expected,(index,mode,m)
# In legacy head mode a hypothetical mixed interval can exceed the
# clock range before free pages restrict how far the scheduler may go.
prof=array.array('q',[0]*(4+4097+64*4096))
for c in (25,26):
    prof[4+4097+4096+c]=5*10**18
(out/'mixed.bin').write_bytes(prof.tobytes())
with (out/'mixed.kvt').open('wb') as f:
    f.write(struct.pack('<4siiii',b'KVT1',1,0,0,3))
    for p,d in ((1,32),(1,32),(32,1)):
        f.write(struct.pack('<qiiiii',0,p,d,-1,0,0))
for mode in (2,101):
    flags=[] if mode==2 else ['--guard=gap','--width=32768','--join=protect','--reg=depth']
    m=run(root/'bin/servefold','mixed.kvt','-',3,1,mode,3,3,1,0,0,2**63-1,2**63-1,
          'mixed.bin','--chunk=1',*flags)
    assert m['done']==3 and m['virtual_ns']==0,(mode,m)
for i in range(int(sys.argv[2]) if len(sys.argv)>2 else 3):compare(i)
src=out/'long.csv'
with src.open('w') as f:
    print('arrival_ns,input_length,output_length',file=f)
    for i in range(55000):
        print(i*2000000+rng.randint(0,1999999),17,1,sep=',',file=f)
results=[]
for variant in ['stream','bounded']:
    extra=[] if variant=='stream' else ['--rank-replay']
    rec=run(root/'servefold','run',src,'--pages',64,'--batch',1,'--engine','stream','--clock','stages',
            '--out',out/variant,*extra)
    metric=json.loads((out/variant/'metrics.jsonl').read_text())
    results.append([metric[k] for k in MEASURES])
assert results[0]==results[1]
print(json.dumps(dict(ranks=results[0],size=55000)))
