"""Graph joins, priority, retry and KV publication on one decision timeline."""
import csv,json,struct,subprocess,sys
from pathlib import Path
root=Path(__file__).resolve().parents[1]
out=Path(sys.argv[1]).resolve()
out.mkdir()
frames=[(0,65,1),(15000000,48,10),(16000000,65,2),(16000000,65,1),(16000000,81,3),(16000000,65,1)]
with (out/'graph.kvt').open('xb') as f:
    f.write(struct.pack('<4s5i',b'KVT1',1,4,1,4,len(frames)))
    for i,row in enumerate(frames):
        f.write(struct.pack('<q5i',*row,-1,0,int(i!=1)))
        if i!=1:f.write(struct.pack('<i',0))
spec="""2 4 3 1 2 0 1000000 500000
2 3 0
2 4 0
3 5 1000
4 5 1000
2 0 9000000 2000000 1
3 1 1000000 0 -1
5 0 12000000 0 -1
4 3
13000000 0 1 0 4
13000001 1 0 2 4
"""
def read(p):
    with p.open() as f:return list(csv.DictReader(f))
def case(name,override='-',pipe=False,old=False):
    d=out/name
    d.mkdir()
    (d/'graph.txt').write_text(spec)
    cmd=[root/'bin/servefold-cluster',out/'graph.kvt','1','1','position','2' if pipe else '5','kv-live-step','0','0','graph.txt','requests.csv']
    cmd+=['routes.csv'] if old else ['--online20','pipe' if pipe else 'builtin','decisions.csv',override,'events.csv']
    with subprocess.Popen(cmd,cwd=d,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as p:
        p.stdin.write('1 2 4 64 16 0 4 64 16 0\n')
        p.stdin.flush()
        msgs=[]
        for line in p.stdout:
            if line.startswith('?'):
                di,i,k,t,s,x,n,*workers=map(int,line.split()[1:])
                assert di==len(msgs) and k==0 and t==s and n==2
                msgs.append(i)
                answer=min(range(2),key=lambda j:(-workers[2*j+1],workers[2*j]))
                p.stdin.write(str(answer)+'\n')
                p.stdin.flush()
            else:
                summary=json.loads(line)
                (d/'summary.json').write_text(line)
        assert p.wait()==0
    assert summary['done']==6 and summary['copy_pages']==4 and summary['flow_end_ns']>summary['finish_ns']
    requests={int(r['id']):r for r in read(d/'requests.csv')}
    graph=read(d/'graph.txt.events.csv')
    if old:return requests
    decisions=read(d/'decisions.csv')
    ids=[int(r['id']) for r in decisions]
    assert ids==[0,1,2,4,3,5] and (not pipe or ids==msgs)
    assert [(r['event'],r['tool_attempt']) for r in graph if r['id']=='2' and r['event'] in ('limited','retry')]==[('limited','0'),('retry','1')]
    assert [int(e['id']) for e in read(d/'events.csv') if e['kind']=='dispatch']==ids
    assert [int(e['seq']) for e in graph if e['time_ns']=='16000000']==[0,1]
    assert any(r['event']=='register' and int(r['time_ns'])==16000000 for r in graph)
    assert all(int(r['dispatch_id'])==j and r['actual_instance']==requests[int(r['id'])]['instance'] and
               r['send_ns']==requests[int(r['id'])]['send'] for j,r in enumerate(decisions))
    print(name,ids,[r['actual_instance'] for r in decisions],summary['finish_ns'],summary['flow_end_ns'])
    return requests,decisions
ref=case('legacy',old=True)
base,log=case('reference')
assert ref==base and case('external',pipe=True)==(base,log)
other=1-int(log[2]['actual_instance'])
actual,changed=case('override','2:'+str(other),pipe=True)
assert changed[:2]==log[:2] and int(actual[2]['instance'])==other
assert any(changed[i]['send_ns']!=log[i]['send_ns'] or changed[i]['actual_instance']!=log[i]['actual_instance'] for i in range(3,6))
print('graph feedback ok')
