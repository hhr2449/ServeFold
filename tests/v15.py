"""V15 round-level oracle and public API checks. Requires make pages."""
from pathlib import Path
import csv
import hashlib
import json
import random
import subprocess
import sys

root=Path(__file__).resolve().parents[1]
out=Path(sys.argv[1]).resolve()
out.mkdir(parents=True)
rng=random.Random(150023)
fixtures=out/'fixture.txt'
log=(out/'checks.jsonl').open('w')
def run(args):
    proc=subprocess.run(list(map(str,args)),cwd=out,capture_output=True,timeout=30)
    if proc.returncode:
        raise RuntimeError((args,proc.stderr[-1000:]))
    return proc

def put(rows):
    with fixtures.open('w') as f:
        for t,p,d,keys in rows:
            print(-1,t,p,d,0,len(keys),*keys,file=f)

def compare(name,P,head,cap,b,q,apc,known,flags,fixed=False,rounds=True):
    exe=root/'bin'/('servefold'+('-H' if head else '')+(f'-p{P}' if P!=16 else ''))
    trace=out/'fixture.kvt'
    run([exe,'--pack',fixtures,trace,apc])
    def call(mode,*opts):
        cmd=[exe,trace,'dump',cap,1,mode,b,q,apc,known,int(rounds)]
        if fixed:cmd.extend([2**63-1,2**63-1,'fixed'])
        if mode>2:
            cmd+=['--guard=gap',*opts]
            if apc:cmd+=['--width=32768','--join=protect']
        proc=run(cmd+flags)
        m=json.loads(proc.stderr if rounds else proc.stdout)
        raw=(out/f'dump.{cap}.{mode}.csv').read_bytes()
        values={k:m[k] for k in ('steps','done','generated','hit','initial_hits','admissions','preempt',
            'redo_tokens','reprocessed','computed','virtual_ns','peak_live','min_free','p90_ttft','p90_e2e')}
        return m,values,raw,proc.stdout if rounds else b''
    _,base,rows,events=call(1)
    _,physical,blocks,grants=call(2)
    assert (base,rows,events)==(physical,blocks,grants),('physical',name,P,head,cap,b,q,apc,known,flags)
    for opts in [[],['--retry=3']] if apc and name.startswith('random') else [[]]:
        m,values,raw,dump=call(110,*opts)
        streamed,sv,sr,sd=call(120,*opts)
        assert (base,rows,events)==(sv,sr,sd),('stream',name,P,head,cap,b,q,apc,known,flags,fixed,opts)
        assert streamed['state_slots']<=b
        variants=[['--calendar=1'],['--calendar=1','--wheel']]
        if m['ids'] and not opts:variants.append(['--direct16'])
        if not head and apc and '--decode-first' not in flags and not m['ids'] and not opts:
            variants.append(['--tails=threshold'])
        for variant in variants:
            cm,cv,cr,cd=call(121,*variant)
            if (base,rows,events)!=(cv,cr,cd):
                (out/'ref.txt').write_bytes(events)
                (out/'cal.txt').write_bytes(cd)
                raise AssertionError(('calendar',name,P,head,cap,b,q,apc,known,flags,fixed,variant,base,cv))
            assert cm['state_slots']<=b
        for key in ('p90_queue_ns','p90_tpot_numerator_ns','p90_tpot_denominator'):
            assert m.get(key)==streamed.get(key),(key,name)
        if (base,rows,events)!=(values,raw,dump):
            (out/'ref.txt').write_bytes(events)
            (out/'exact.txt').write_bytes(dump)
            raise AssertionError((name,P,head,cap,b,q,apc,known,flags,fixed,opts,base,values))
        print(json.dumps(dict(name=name,P=P,head=head,cap=cap,batch=b,budget=q,apc=apc,known=known,
              flags=flags+opts,fixed=fixed,rounds=rounds,requests=m['n'],sha=hashlib.sha256(rows).hexdigest(),
              slots=streamed['state_slots'],paid=cm['calendar_paid'],guards=m['guards'],direct=m['direct_guards'],jump=m['jump_steps'],**values)),file=log,flush=True)
    return m, list(csv.DictReader(rows.decode().splitlines()))

def fixture(name,cap,b,q,rows,*flags):
    put([(0,*r) for r in rows])
    return compare(name,16,0,cap,b,q,1,0,list(flags))

m,rows=fixture('three',4,3,64,[(1,2,[]),(49,1,[]),(16,2,[])],'--chunk=16','--epoch=1,64,48')
assert rows[2]['hit']=='16' and m['private_pool']=='anonymous'
m,_=fixture('direct',1024,2,128,[(16384,1,[])]*2,'--chunk=64')
assert m['failed']==0 and m['direct_guards'] and m['guard_jumps']>=126
m,rows=fixture('budget',3,2,40,[(1,4,[]),(33,1,[])],'--epoch=1,40,32')
assert rows[1]['admit']=='5040001'
_,rows=fixture('publication',2,2,32,[(15,2,[1]),(17,1,[1])])
assert rows[1]['hit']=='16'
put([(0,15,2,[1]),(0,15,35,[1,2,3]),(0,1,3,[]),(15000000,49,1,[1,2,3])])
_,rows=compare('hidden-copy',16,0,4,4,64,1,0,[])
assert rows[-1]['hit']=='48'
fixture('published-at-zero-room',2,2,2,[(16,1,[0])]*2,'--chunk=1')
fixture('atomic',6,3,64,[(49,2,[]),(32,2,[]),(10,1,[])],'--atomic-prefill')
for P in [8,16,32,64]:
    for b in (64,128,256,512,1024,2048):
        put([(0,P+1,5,[42])]*b)
        m,_=compare('wide',P,0,b+1,b,b+P,1,0,[])
        assert m['peak_live']==b and m['initial_hits']==(b-1)*P
    for case in range(int(sys.argv[2]) if len(sys.argv)>2 else 24):
        n=rng.randint(4,32)
        b=rng.randint(2,min(n,12))
        q=rng.randint(max(b,P),6*P)
        apc=int(case%4!=0)
        rows=[]
        now=0
        for i in range(n):
            p=rng.randint(1,6*P)
            d=rng.randint(1,3*P)
            keys=[] if case%3==0 else [rng.randrange(1+(j>1)) for j in range((p+d-1)//P)]
            rows.append((now,p,d,keys))
            now+=rng.choice([0,0,5000000,1000000])
        put(rows)
        flags=['--chunk='+str(rng.choice([1,P-1,2*P,4*P]))]
        if case%2:flags+=['--epoch='+str(rng.randint(1,12))+','+str(rng.randint(b,5*P))+','+str(rng.randint(1,4*P))]
        if case%7 in (0,1):flags=['--fair-chunk='+str(1+case%P)]
        if case%7 in (2,3):flags=flags[:1]+[f'--surge={1+case%n},{b+case%(6*P)},{case%(2*P)}']
        if case%5<2:flags+=['--decode-first']
        cap=max((p+d+P-2)//P for _,p,d,_ in rows)+rng.randrange(b*3)
        compare('random'+str(case),P,int((case//2)%2),cap,b,q,apc,int(case%7<2),flags,case%5==2)
log.close()
data=out/'cancel.csv'
data.write_text('arrival_ns,input_length,output_length,stop_after\n0,1,5,2\n0,49,1,\n0,16,2,\n')
events=out/'events.csv'
events.write_text('id,cancel_ns\n1,8000000\n')
args=[root/'servefold','run',data,'--pages',4,'--batch',3,'--budget',64,'--chunk',32,'--cancel',events,'--requests','--out',out/'stop']
r=json.loads(run(args).stdout)['result']
with (out/'stop/requests_0.csv').open() as f:rows=list(csv.DictReader(f))
assert r['cancel']==1 and r['done']==2 and rows[2]['hit']=='16' and rows[0]['generated']=='2'
print('V15 differential cases and cancellation passed')
