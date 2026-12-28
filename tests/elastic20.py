"""Cold starts, scale-in, drain and cache invalidation. All fixture times are ms."""
import csv, json, struct, subprocess, sys
from pathlib import Path
root = Path(__file__).resolve().parents[1]
exe = root/'bin/servefold-cluster'
out = Path(sys.argv[1]).resolve()
out.mkdir()
trace = out/'test.kvt'
rows = [(0,0,2),(16,0,3),(16,1,3),(22,0,2),(33,0,2),(60,0,2)]
with trace.open('xb') as f:
    f.write(struct.pack('<4s6i', b'KVT1',1,2,2,1,1,len(rows)))
    for ts,key,n in rows:
        f.write(struct.pack('<q6i', ts*10**6,24,n,-1,0,1,key))

schedule = [(0,0,5,22),(1,10,12,32),(0,35,40,-1)]
fixed = [(0,0,0,-1),(1,0,0,-1)]


def run(name, plan, policy=5, override='-', denied=None):
    d = out/name
    d.mkdir()
    n = len(plan) if plan else 2
    grid = f'1 {n} '+'4 64 32 0 '*n+'\n'
    if plan:
        (d/'life').write_text(''.join(f'{slot} {a*10**6} {b*10**6} {c*10**6 if c>=0 else -1}\n'
                                      for slot,a,b,c in plan))
    cmd = [exe,trace,'1','1','stages',str(policy),'elastic20' if plan else 'reference','0','0',
           'life' if plan else '-','requests.csv','--online20','builtin','decisions.csv',override,'events.csv']
    p = subprocess.run(cmd,cwd=d,text=True,capture_output=True,input=grid)
    if denied:
        (d/'stderr').write_text(p.stderr)
        assert p.returncode==2 and denied in p.stderr, (name,p.stderr)
        return
    assert p.returncode==0, p.stderr
    (d/'result.json').write_text(p.stdout)
    result = json.loads(p.stdout)
    assert result['done']==len(rows) and result['delivered']==sum(n for _,_,n in rows)
    def read(file):
        with (d/file).open() as f:
            return {int(r['id']):r for r in csv.DictReader(f)}
    r = read('requests.csv')
    assert sorted(r)==list(range(len(rows)))
    return r,read('decisions.csv')


actual,decision = run('scale',schedule)
print('id instance arrival dispatch admit first finish hit')
for i,x in sorted(actual.items()):
    print(i,x['instance'],x['send'],decision[i]['send_ns'],x['admit'],x['first'],x['finish'],x['hit'])
    assert int(x['send']) == rows[i][0]*10**6 and int(x['admit']) >= int(decision[i]['send_ns'])
assert [int(actual[i]['instance']) for i in range(6)] == [0,0,1,1,2,2]
assert [int(decision[i]['send_ns']) for i in range(6)] == [v*10**6 for v in [5,16,16,22,40,60]]
assert [int(actual[i]['hit']) for i in [1,3,4,5]] == [16,0,0,16]
assert decision[4]['visible_prefix_pages']=='0' and decision[5]['visible_prefix_pages']=='1'
assert int(actual[1]['finish'])==31_000_000
with (out/'scale/life.events.csv').open() as f:
    life = list(csv.DictReader(f))
timeline = {(int(r['instance']),r['kind']):int(r['time_ns']) for r in life}
assert timeline[0,'stop']==22_000_000 and timeline[0,'drained']==31_000_000
assert timeline[1,'drained']==max(32_000_000, int(actual[3]['finish']), int(actual[2]['finish']))
assert timeline[2,'create']==35_000_000 and timeline[2,'ready']==40_000_000
for code in (0,2,5):
    assert run('always-'+str(code),fixed,code)==run('static-'+str(code),None,code)
assert run('recreate-at-drain',schedule[:2]+[(0,31,40,-1)])[0]==actual
run('draining',schedule[:2]+[(0,29,40,-1)],denied='not drained')
run('before-ready',schedule,override='0:1',denied='serving')
run('after-stop',schedule,override='3:0',denied='serving')
run('capacity-gap',schedule[:2],denied='no future service')
run('invalid-clock',[(0,0,5,5)],denied='expected sorted')
print('PASS lifecycle, cold miss, exactly-once, three static controls and five refusals')
