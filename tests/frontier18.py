"""Check both directions of the dispatch-tape certificate, not just aggregate equality."""
from pathlib import Path
import csv,itertools,random,subprocess,struct,tempfile,json,os
exe=Path(__file__).resolve().parents[1]/'bin/servefold-cluster'
g=random.Random(620909)
compare=classes=steps=preempt=executed=0
with tempfile.TemporaryDirectory() as td:
    p=Path(td)
    for case in range(12):
        with (p/'i.kvt').open('wb') as f:
            f.write(struct.pack('<4siii6ii',b'KVT1',1,12,6,*([2]*6),47))
            t=0
            for i in range(47):
                t+=g.choice([0,1,5,10,100] if case%2 else [0,0,1,5])*1000000
                a=g.randrange(2)
                keys=[a,2+2*a+g.randrange(2)][:g.choice([0,1,2,2])]
                f.write(struct.pack(f'<qiiiii{len(keys)}i',t,g.randint(1,34)+len(keys)*32,g.choice([1,5,13,43]),-1,0,len(keys),*keys))
        limits=[0,1,2,3,5,8,16,32,2147483647]
        grid=list(itertools.product(range(1,8),limits))
        g.shuffle(grid)
        def spec(m,l):
            return str(m)+' '+''.join(f'{4+j%2} {48+j} {9+case%4+j%2} {16 if j%3 else 0} ' for j in range(m))+str(l)+'\n'
        def run(method,plans,detail=False):
            cmd=[exe,p/'i.kvt',1,case%4,'stages' if case%2 else 'position',5,method,case%3*5000000,case%5*5000000,'-']
            cmd.extend([p/'rows',p/'routes'] if detail else ['-'])
            r=subprocess.check_output(list(map(str,cmd)),text=True,input=str(len(plans))+'\n'+''.join(spec(*x) for x in plans),
                env=dict(os.environ,SERVEFOLD_SPARSE=str(case%2)))
            return list(map(json.loads,r.splitlines()))
        def read(name):
            with (p/name).open() as f:
                it=csv.reader(f)
                next(it)
                return tuple(sorted(tuple(map(int,row)) for row in it))
        ref=[]
        for x in grid:
            r,=run('kv-limit-step',[x],True)
            rows,routes=read('rows'),read('routes')
            ref.append((tuple(i[3] for i in routes),rows,routes))
            steps+=r['steps']
            preempt+=r['preempt']
        expect=len(set(x[0] for x in ref))
        classes+=expect
        for method in ['kv-suffix','kv-branch','kv-frontier']:
            raw=run(method,grid)
            assert len(raw)==len(grid)
            for i,r in enumerate(raw):
                j=r['reuse_of']
                if j>=0:
                    assert ref[i]==ref[j],(case,method,grid[i],grid[j])
                    continue
                if method!='kv-frontier':continue
                executed+=1
                check,=run(method,[grid[i]],True)
                assert (read('rows'),read('routes'))==ref[i][1:],(case,grid[i])
                for k,(m,l) in enumerate(grid):
                    a=r['actors_used']
                    lo,hi=r['tight' if m==a else 'spare']
                    ok=m>=a and lo<=l<=hi
                    assert ok==(ref[k][0]==ref[i][0]),(case,grid[i],grid[k],a,r['tight'],r['spare'])
                    compare+=1
assert executed==classes
print(json.dumps(dict(grids=case+1,points=len(grid)*(case+1),classes=classes,tests=compare,steps=steps,preempt=preempt)))
