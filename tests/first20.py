"""Whole-grid and actual early exit, including reuse of an infeasible result."""
import json, struct, subprocess, sys
from pathlib import Path
out=Path(sys.argv[1]).resolve()
out.mkdir()
exe=Path(__file__).resolve().parents[1]/'bin/servefold-cluster'
src=out/'burst.kvt'
with src.open('xb') as f:
    f.write(struct.pack('<4s5i',b'KVT1',1,1,1,1,12))
    for i in range(12):
        f.write(struct.pack('<q6i',0,24,2,-1,0,1,0))
grid=[(m,k) for m in (1,2,4) for k in (0,8)]
spec=str(len(grid))+'\n'+''.join(str(m)+' '+'1 64 32 0 '*m+str(k)+'\n' for m,k in grid)


def run(label,limits=None,method='kv-frontier'):
    args=[exe,src,'1','1','stages','5',method,'0','0','-','-']
    if limits:
        args.extend(['--first20',*map(str,limits)])
    p=subprocess.run(args,text=True,input=spec,capture_output=True,check=True)
    (out/(label+'.jsonl')).write_text(p.stdout)
    cells=list(map(json.loads,p.stdout.splitlines()))
    values=[]
    for i,r in enumerate(cells):
        assert r['ordinal']==i
        source=cells[r['reuse_of']] if r['reuse_of']>=0 else r
        values.append((source['p90_ttft_ns'],source['p90_e2e_ns']))
    if limits:
        expected=next((i for i,(a,b) in enumerate(complete) if a<=limits[0] and b<=limits[1]),None)
        n=len(complete) if expected is None else expected+1
        assert values==complete[:n] and json.loads(p.stderr)==dict(first_feasible=expected,searched=n)
        (out/(label+'.choice.json')).write_text(p.stderr)
        print(label,p.stderr.strip())
    else:
        assert len(values)==len(grid) and cells[1]['reuse_of']==0
    return values


complete=run('full')
print('all',complete)
assert complete[2][0]<complete[0][0] and complete[2][1]<complete[0][1]
run('equal',complete[2])
run('none',(0,0))
run('first',complete[0])
run('no-reuse',complete[2],'kv-limit')
run('only-ttft-fails',(complete[2][0]-1,complete[2][1]))
