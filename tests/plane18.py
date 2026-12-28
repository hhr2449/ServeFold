"""Exact partition and stronger simple branch bound, including the two-interval witness."""
from pathlib import Path
from itertools import product
import subprocess,struct,json,tempfile,random
exe=Path(__file__).resolve().parents[1]/'bin/servefold-cluster'
g=random.Random(84840)
rows=[(0,17,4,[0]),(0,17,1,[1]),(1,17,1,[1]),(1,17,1,[0]),(1,17,1,[0]),(10000000,17,1,[0])]
stats=dict(points=0,regions=0,branches=0,checks=0)
def region(r,m,l):
    width=r['actors_used']
    low,high=r['tight' if m==width else 'spare']
    return width<=m and low<=l<=high
def sig(r):
    return [r[k] for k in ('actors_used','done','busy_ns','preempt','hit_tokens','computed','p90_ttft_ns','p90_e2e_ns','steps')]+[r['actors'][:r['actors_used']]]
with tempfile.TemporaryDirectory() as td:
    src=Path(td)/'a.kvt'
    for case in range(15):
        if case:
            t=0
            rows=[]
            for i in range(18):
                t+=g.choice([0,1,5000000,20000000])
                rows.append((t,g.randint(17,63),g.randint(1,18),[g.randrange(2)] if i%4 else []))
        with src.open('wb') as f:
            f.write(struct.pack('<4s6i',b'KVT1',1,2,2,1,1,len(rows)))
            for t,p,d,ids in rows:
                f.write(struct.pack(f'<qiiiii{len(ids)}i',t,p,d,-1,0,len(ids),*ids))
        base=f'{1 if not case else 4} 32 {8 if not case else 5} 0 '
        grid=list(product(range(1,len(rows)+2),range(len(rows)+1)))
        def call(engine):
            payload='1 1 '+base
            if engine=='kv-limit-step':
                payload=str(len(grid))+'\n'+'\n'.join(str(m)+' '+base*m+str(l) for m,l in grid)
            cmd=[exe,src,1,case%4,'position' if case%2 else 'stages',5,engine,case%3*5000000,case%3*1000000,'-','-']
            return list(map(json.loads,subprocess.check_output(list(map(str,cmd)),input=payload,text=True).splitlines()))
        ref=call('kv-limit-step')
        assert len(ref)==len(grid)
        stats['points']+=len(grid)
        for engine in ('kv-plane','kv-plane-branch'):
            regions=call(engine)
            stats['regions' if engine=='kv-plane' else 'branches']+=len(regions)
            if case==0 and engine=='kv-plane':
                x,=[r for r in regions if region(r,2,2)]
                assert x['tight']==[1,2] and x['spare']==[2,2]
            for (m,l),actual in zip(grid,ref):
                r,=[z for z in regions if region(z,m,l)]
                assert sig(r)==sig(actual),(case,engine,m,l)
                stats['checks']+=1
print(json.dumps(stats))
