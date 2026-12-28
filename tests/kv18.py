"""Differential KV placement, including stale samples, complete misses and page cuts."""
import csv, json, random, struct, subprocess, sys, tempfile
from pathlib import Path

root=Path(__file__).resolve().parents[1]
exe=root/'bin/servefold-cluster'
engines=sys.argv[1:] or ['kv-index','kv-batch','kv-level','kv-deep','kv-resident','kv-demand']
rng=random.Random(2137)
count=hits=lost=rows_checked=0
with tempfile.TemporaryDirectory() as tmp:
    wd=Path(tmp)
    def check(rows,widths,m,b,q,cap,period=0,delay=0,clock='stages',chunk=0,reserve=1):
        global count,hits,lost,rows_checked
        with (wd/'in.kvt').open('wb') as f:
            f.write(struct.pack('<4siii',b'KVT1',1,sum(widths),len(widths)))
            f.write(struct.pack(f'<{len(widths)+1}i',*widths,len(rows)))
            for t,p,d,keys in rows:
                f.write(struct.pack(f'<qiiiii{len(keys)}i',t,p,d,-1,0,len(keys),*keys))
        spec=f'1 {m} '+''.join(f'{max(1,b-i%2)} {q} {cap+i%2} {chunk} ' for i in range(m))
        def invoke(engine):
            cmd=[exe,wd/'in.kvt',1,reserve,clock,5,engine,period,delay,'-',wd/'done',wd/'routes']
            run=subprocess.run(list(map(str,cmd)),text=True,capture_output=True,input=spec)
            assert not run.returncode,(count,engine,run.stderr)
            out=json.loads(run.stdout)
            def load(name):
                with (wd/name).open() as f:
                    it=csv.reader(f)
                    next(it)
                    return sorted(tuple(map(int,r)) for r in it)
            a,c=load('routes'),load('done')
            assert len(a)==len(c)==len(rows)
            for i,(r,d) in enumerate(zip(a,c)):
                t=max(0,rows[i][0]-delay)
                assert r[:4]==(i,rows[i][0],t//period*period if period else t,d[1]) and d[0]==i
            return [x+y[1:] for x,y in zip(a,c)], {k:out[k] for k in ('steps','preempt','computed','actors','hit_tokens','redo_tokens','p90_ttft_ns','p90_e2e_ns','busy_ns')}
        ref,fields=invoke('reference')
        for engine in engines:
            got,agg=invoke(engine)
            for i,(x,y) in enumerate(zip(ref,got)):
                assert x==y,(count,engine,i,x,y)
            assert agg==fields,(count,engine,agg,fields)
        hits+=fields['hit_tokens']
        lost+=fields['preempt']
        count+=1
        rows_checked+=len(rows)
        return ref
    T=5000000
    first=check([(0,16,1,[0]),(T,17,1,[0]),(T,17,1,[0]),(T,17,1,[1])],[1,1],2,2,48,5)
    assert [r[3:6] for r in first]==[(0,0,0),(0,1,0),(0,1,1),(1,0,0)]
    check([(0,17,1,[0]),(T,17,2,[0]),(2*T,17,1,[0]),(3*T,17,2,[1]),(5*T,17,1,[0])],[1,1],1,1,32,2,0,T)
    for m in (2,4,65,129):
        init=[(0,17,1,[i]) for i in range(m)]
        src=init+[(T,17,1,[i]) for i in reversed(range(m))]
        got=check(src,[1]*m,m,1,32,4)
        assert [r[3] for r in got[m:]]==list(reversed(range(m)))
    check([(i*T,32,3,[]) for i in range(60)],[],4,3,48,5,2*T,T)
    for k in range(26):
        ts=0
        seq=[]
        for i in range(200):
            ts+=rng.choice([0,0,1,T-1,T,T+1])
            g=rng.randrange(2)
            keys=[g,2+g*4+rng.randrange(4)]
            d=rng.choice([1,2,19,49])
            p=rng.choice([16,32,33,64,65,79])
            seq.append((ts,p,d,keys[:min(2,(p+d-1)//32)]))
        check(seq,[2]*10,[2,4,8,17][k%4],6,39,9+k%6,[0,T,3*T][k%3],T*(k%4),
              'position' if k%2 else 'stages', [0,16,19][k%3],k%2)
print(json.dumps(dict(cases=count,rows=rows_checked,preempt=lost,hits=hits,engines=engines)))
