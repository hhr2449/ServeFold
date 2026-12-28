"""Verify every accepted box, including cache growth with surviving evictions."""
from pathlib import Path
import json,itertools,random,struct,subprocess,tempfile

exe=Path(__file__).resolve().parents[1]/'bin/servefold-cluster'
rng=random.Random(4425)
n=skips=capacity=evicts=overlaps=0
keys='done delivered actors busy_ns drain_ns finish_ns p90_ttft_ns p90_e2e_ns steps computed preempt initial_hits hit_tokens redo_tokens'.split()
with tempfile.TemporaryDirectory() as tmp:
    path=Path(tmp)/'check.kvt'
    for z in range(32):
        m=[1,2,3,5][z%4]
        t=0
        with path.open('wb') as f:
            f.write(struct.pack('<4siii12ii',b'KVT1',1,24,12,*([2]*12),68))
            for i in range(68):
                t+=rng.choice([0,1,5,200 if z%3 else 0])*1000000
                g=rng.randrange(3)
                row=[g,3+3*g+rng.randrange(3)][:rng.randrange(3)]
                p=rng.randrange(1,42)+32*len(row)
                f.write(struct.pack(f'<qiiiii{len(row)}i',t,p,rng.choice([1,3,12,35]),-1,0,len(row),*row))
        grid=list(itertools.product([10,11,13,23,48,64],[6,3],[128,64],[0,32]))
        spec=str(len(grid))+'\n'+'\n'.join(str(m)+' '+''.join(f'{b} {q} {c+j%2} {h} ' for j in range(m)) for c,b,q,h in grid)
        def run(method):
            cmd=[exe,path,1,z//4%4,'stages' if z%2 else 'position',5,method,z%5*5000000,z%3*5000000,'-','-']
            return list(map(json.loads,subprocess.check_output(list(map(str,cmd)),input=spec,text=True).splitlines()))
        base=run('reference')
        proof=run('kv-cover')
        assert len(base)==len(grid)==len(proof)
        for k,r in enumerate(proof):
            p=r['reuse_of']
            n+=1
            if p>=0:
                skips+=1
                if grid[p][0]!=grid[k][0]:
                    capacity+=1
                    evicts+=proof[p]['eviction_stamps']>0
                    overlaps+=proof[p]['shadow_overlap']>0
                r=proof[p]
            for key in keys:
                assert r[key]==base[k][key],(z,k,p,key,r[key],base[k][key],grid[k],grid[p])
assert evicts and overlaps
print(json.dumps(dict(cells=n,skips=skips,capacity=capacity,with_evictions=evicts,with_overlap=overlaps)))
