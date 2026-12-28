"""One opportunity per session. Receives an immutable history table, never a test trace."""
import csv
from collections import deque
import json
from pathlib import Path
import runpy
from statistics import median

offer=runpy.run_path(str(Path(__file__).with_name('offer.py')))['offer']
BASE=60_000_000_000

def resources(n):
    return dict(pool=dict(instances=n,pages=32768,batch=24,budget=768),model='position',
                apc='on',admission='grant',period_ns=0,delay_ns=0,seed=22,
                slo=dict(ttft_ms=250,e2e_ms=5000,min_rate=0.95))

def estimate(history,p,level):
    return history['lengths'].get(str(p.bit_length()),history['global'])[level]

def proxy(record,now,prior,level):
    at,p,pages=record
    fresh=p-min(p-1,16*pages)
    # Linear price is used only to approximate age. Retain at least one
    # position and one emission per assumed outstanding request.
    dt=now-at
    prefill=5_000_000*((fresh+767)//768)+40_000*fresh
    remain=max(1,fresh-dt*768//(5_000_000+768*40_000))
    d=estimate(prior,p,level)
    return remain,max(1,d-max(0,dt-prefill)//5_040_000)

def scenario(prior,p,now,q,h,log,level):
    rows=[]
    for j,count in enumerate(h):
        if count:
            # Warm an exact prefix on worker j. The target's remaining pages
            # have no prior owners. The clock is idle until the new cohort.
            rows.append((0,16*count,1,range(1,count+1),j))
    for j,n in enumerate(q):
        if n:
            for record in list(log[j])[-n:]:
                prompt,d=proxy(record,now,prior,level)
                rows.append((BASE,prompt,d,(),j))
    rows.append((BASE,p,estimate(prior,p,level),range(1,max(h)+1),None))
    return rows

def predict(rows,n,move,d):
    # This call consumes only generated local inputs. No held-out source or
    # future label is available through the policy interface.
    import servefold as sf
    src=d/'cohort.csv'
    if not src.exists():
        with src.open('x',newline='') as f:
            w=csv.writer(f)
            w.writerow(['arrival_ns','input_length','output_length','prefix'])
            for at,p,steps,blocks,_ in rows:
                w.writerow([at,p,steps,' '.join(map(str,blocks))])
    def fixed(view):
        dest=rows[view.request_id][-1]
        return move if dest is None else dest
    dest=d/f'arm{move}'
    sf.online(resources(n),trace=src,out=dest,policy=fixed)
    with (dest/'requests.csv').open() as f:
        data={int(r['id']):r for r in csv.DictReader(f)}
    active=[data[i] for i,r in enumerate(rows) if r[0]==BASE]
    times=[int(x['finish'])-BASE for x in active]
    tt=[int(x['first'])-BASE for x in active]
    return dict(joint=sum(x<=250_000_000 and y<=5_000_000_000 for x,y in zip(tt,times)),
                target_ns=times[-1],sum_ns=sum(times),target_hit=int(active[-1]['hit']))

def decision(arms):
    return (all(x['delta_joint']>=0 and x['delta_target_ns']<=10_000_000 for x in arms)
            and median(x['delta_sum_ns'] for x in arms)<0)

class Online:
    def __init__(self,prior,root):
        self.prior=prior
        self.root=Path(root)
        self.log=None
        self.lock=None
        self.unobserved=0
        self.too_expensive=0

    def __call__(self,view):
        q=[x.unfinished for x in view.workers]
        h=[min(x.visible_prefix_pages,(view.prompt-1)//16) for x in view.workers]
        if self.log is None:
            self.log=[deque(maxlen=32) for _ in q]
        pick=offer(view.prompt,q,h)
        selected=pick['base']
        if self.lock is None:
            if view.send_ns!=view.sample_ns:
                self.unobserved+=1
            elif pick['reason']=='cache_risk':
                self.too_expensive+=1
            elif pick['reason']=='candidate':
                selected=self.resolve(view,q,h,pick)
        self.log[selected].append((view.send_ns,view.prompt,h[selected]))
        return selected

    def resolve(self,view,q,h,pick):
        self.root.mkdir(parents=True)
        base,other=pick['base'],pick['alternate']
        evidence=[]
        if sum(q)>32:
            status='outside_population'
        elif any(n>len(log) for n,log in zip(q,self.log)):
            status='missing_history'
        else:
            status='evaluated'
            for level in range(3):
                path=self.root/str(level)
                path.mkdir()
                rows=scenario(self.prior,view.prompt,view.send_ns,q,h,self.log,level)
                a,b=(predict(rows,len(q),j,path) for j in (base,other))
                if a['target_hit']!=h[base]*16 or b['target_hit']!=h[other]*16:
                    status='prefix_reconstruction_failed'
                    break
                evidence.append(dict(level=level,base=a,alternate=b,
                    **{'delta_'+k:b[k]-a[k] for k in ('joint','target_ns','sum_ns')}))
        passed=status=='evaluated'
        selected=other if passed and decision(evidence) else base
        mid=other if passed and decision(evidence[1:2]) else base
        self.lock=dict(id=view.request_id,dispatch=view.dispatch_id,send_ns=view.send_ns,
                       sample_ns=view.sample_ns,prompt=view.prompt,unfinished=q,pages=h,
                       offer=pick,chosen=selected,median_only=mid,status=status,scenarios=evidence,
                       earlier_stale=self.unobserved,earlier_high_risk=self.too_expensive)
        # Commit the proposal before native dispatch resumes.
        with (self.root/'choice.json').open('x') as f:
            json.dump(self.lock,f,indent=2)
        return selected
