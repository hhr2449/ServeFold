"""Small analytical orbits including an idle return that immediately saturates."""
from orbit import decide
from bounds import bound
from finite import replay
import json
from pathlib import Path

home = Path(__file__).parent
base = json.loads((home/'critical.json').read_text())
x = decide(**base)
assert x["result"] == "divergent" and x["dt_ns"] == 70000000
assert x["steps"] >= 60000004 and x["examined"] < 100
base.update(period=25000000, arrivals=[(25000000,5,4)])
for h, target in [(3,"bounded"),(4,"divergent"),(5,"bounded")]:
    assert decide(**dict(base,burst=[(5,4)]*h))["result"] == target
x = decide(100000000, [(5000000,1,1)]*2, [], 2, 2, 2, 1, limit=5)
assert x["result"] == "bounded" and x["served"] == 2 and x["dt_ns"] == 100000000
count = 0
for P in [8,16,32,64]:
    for Q in [2*P,5*P]:
        C = 2*Q//P
        for r in {1, P//2, P-1}:
            p = 2*Q-r
            w = 15000000+40000*(p+1)+(p+1)*(p+2)//2
            waste = 40000*r+r*(r+1)//2
            for T in (w-1,w,w+waste-1,w+waste):
                for slots in [C,C+1]:
                    result = decide(T,[(T,p,2)],[(p,2)]*2,slots,2,Q,Q,
                                    "position",page_size=P,limit=100)
                    target = "bounded" if T >= w+waste*(slots-C) else "divergent"
                    assert result["result"] == target,(P,Q,r,T,slots,target,result)
                    count += 1
a = 5000000
job = dict(period=a-1, arrivals=[(a-1,1,1)], burst=[], pages=2, batch=2, budget=2, fair=1)
for opts in ({}, dict(sparse=True,probe=True)):
    x, book = replay(dict(job,**opts),a*a)
    assert x['result']=='complete' and x['examined']<20
    assert x['p90_ttft']==19*a//10-1
    assert book.violations(a,2*a)==a*(a-1)
    for j in (0,a-1,a,a*a-1):
        t = (j+1)*(a-1)
        st = t+j%a
        assert book.lookup(j)==[j,t,st,st+a,st+a,0,0,1]
x, book = replay(json.loads((home/'critical.json').read_text()),10**11)
assert x['steps']==399980000000 and x['last_finish_ns']==3499799999940000000
assert x['p90_ttft']==899800090014999997
types = [(16,8),(32,6),(49,2)]
x = decide(60000000,[(i*20000000,p,d) for i,(p,d) in enumerate(types,1)],
           types*2,12,4,48,4,"position",probe=True,enclose=True,limit=150)
assert x['result']=='bounded'
lo,hi = x['invariant']['interval']
assert lo <= x['age_ns'] <= hi
start = lo
for edge in sorted(x['invariant']['returns'],key=lambda e:e['lo']):
    assert edge['lo'] <= start
    d = edge['drift_ns']
    assert lo <= edge['lo']+d <= edge['hi']+d <= hi
    start = max(start,edge['hi']+1)
assert start==hi+1
job = json.loads((home/'peak.json').read_text())
assert decide(**job)['peak_seen']==2
peak, table = bound(job)
assert peak['peak']==3 and peak['round']==20 and peak['time_ns']==96280043
assert len(table)==4 and bound(job,limit=1)[0]['result']=='unresolved'
print(count, "capacity boundaries plus critical, parity and idle cases passed")
