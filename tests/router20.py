"""Generate synthetic shared inputs and verify the live external router at the native boundary."""
import csv, hashlib, json, struct, subprocess, sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
exe = root/'bin/servefold-cluster'
out = Path(sys.argv[1]).resolve()
out.mkdir()
lib = out/'cold.so'
subprocess.run(['g++','-shared','-fPIC','-I',root/'src',root/'examples/router20/cold.cpp','-o',lib],check=True)
grid = '1 2 4 64 32 0 4 64 32 0\n'
trace = out/'tiny.kvt'
with trace.open('xb') as f:
    rows = [(0,0),(0,1),(0,0),(0,1),(50_000_000,0),(50_000_000,1),(110_000_000,0)]
    f.write(struct.pack('<4s6i',b'KVT1',1,2,2,1,1,len(rows)))
    for ts,key in rows:
        f.write(struct.pack('<q6i',ts,24,2,-1,0,1,key))
print('input',hashlib.sha256(trace.read_bytes()).hexdigest(),flush=True)

def table(p):
    with p.open() as f:
        return {int(r['id']):r for r in csv.DictReader(f)}

def run(name,code,policy='builtin',override='-',delay=0,bad=False):
    d=out/name
    d.mkdir()
    cmd=[str(exe),str(trace),'1','1','position',str(code),'reference','0',str(delay),'-','requests.csv']
    if policy:
        cmd.extend(['--online20',policy,'decisions.csv',override,'events.csv'])
    with subprocess.Popen(cmd,cwd=d,text=True,stdout=subprocess.PIPE,stdin=subprocess.PIPE,
                          stderr=subprocess.PIPE) as p, (d/'wire.txt').open('w') as wire:
        p.stdin.write(grid)
        p.stdin.flush()
        for line in p.stdout:
            if not line.startswith('? '):
                (d/'summary.json').write_text(line)
                assert json.loads(line)['done']==len(rows)
                continue
            di,i,attempt,send,sample,prompt,n,*workers=map(int,line.split()[1:])
            assert di==i and attempt==0 and sample<=send and n==2 and len(workers)==4
            answer=2 if bad else min(range(n),key=lambda k:(workers[2*k+1],workers[2*k]))
            wire.write(line+str(answer)+'\n')
            p.stdin.write(str(answer)+'\n')
            p.stdin.flush()
        err=p.stderr.read()
        (d/'error.txt').write_text(err)
        assert p.wait()==(2 if bad else 0),(name,err)
    if bad:
        assert err
        print(name,err.strip())
        return
    return table(d/'requests.csv'), table(d/'decisions.csv') if policy else None

for code,label in [(0,'rr'),(2,'least'),(5,'kv')]:
    ref,_=run(label+'-v18-path',code,None)
    got,decision=run(label,code)
    assert ref==got and all(r['instance']==decision[i]['actual_instance'] for i,r in got.items())
    print(label, [got[i]['instance'] for i in range(len(rows))])
    if code==2:
        same,_=run('same',code,override='2:0')
        changed,actions=run('override',code,override='2:1')
        assert same==got and all(actions[i]==decision[i] for i in (0,1))
        assert all(changed[i]['instance']==got[i]['instance'] for i in (0,1))
        assert actions[2]['proposed_instance']=='0' and actions[2]['actual_instance']=='1'
        assert actions[3]['proposed_instance']!=decision[3]['proposed_instance']
cold,log=run('cold',2,'pipe')
assert cold==run('dso',2,'so:'+str(lib))[0]
assert log[4]['actual_instance']=='1' and log[4]['visible_prefix_pages']=='0'
delayed,record=run('delayed',5,delay=100_000_000)
assert record[4]['sample_ns']=='0' and record[4]['visible_prefix_pages']=='0' and delayed[4]['hit']=='16'
assert decision[4]['sample_ns']=='50000000' and decision[4]['visible_prefix_pages']=='1'
run('illegal',2,'pipe',bad=True)
for j,rule in enumerate(('2:2','7:0','2:0,2:1')):
    run('invalid-'+str(j),2,override=rule,bad=True)
print('router20 ok')

# Same-clock order may not be determined by future response lengths.
for lengths in [(2,1),(1,2)]:
    stub=out/f'order-{lengths[0]}.kvt'
    with stub.open('xb') as f:
        f.write(struct.pack('<4s4i',b'KVT1',0,0,0,2))
        for d in lengths:
            f.write(struct.pack('<q5i',0,24,d,-1,0,0))
    cmd=[exe,stub,'0','1','position','0','reference','0','0','-','-','--online20','builtin','-','-',stub.with_suffix('.csv')]
    result=subprocess.run(cmd,input=b'1 1 4 64 32 0\n',capture_output=True,check=True)
    with cmd[-1].open() as f:
        events=list(csv.DictReader(f))
    for kind in ('admit','first'):
        assert [e['id'] for e in events if e['kind']==kind]==['0','1']
for idx,value in [(2,'2'),(5,'2junk'),(7,'0.5'),(13,stub)]:
    badargs=cmd.copy()
    badargs[idx]=value
    p=subprocess.run(badargs,input=b'1 1 4 64 32 0\n',capture_output=True)
    assert p.returncode==2
    print(idx,p.stderr.decode().strip())
print('event tie, latency and argument checks ok')
