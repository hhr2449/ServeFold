"""Size a replica pool from a public workload. All times are integer nanoseconds."""
import argparse
import csv
import json
import os
from pathlib import Path
import runpy
import subprocess
import time

HERE=Path(__file__).resolve().parent
reader=runpy.run_path(str(HERE/'inputs.py'))
digest=reader['digest']
ROUTES={'rr':0,'least':2,'kv':5}
FIELDS={'requests':'id instance send admit first finish hit preempt computed',
        'decisions':'id send_ns sample_ns proposed_instance actual_instance visible_prefix_pages unfinished_before'}


def cell(text):
    m,route,p,b,q=text.split(',')
    result=int(m),route,int(p),int(b),int(q)
    if route not in ROUTES or min(result[0],*result[2:])<=0 or result[3]>result[4]:
        raise ValueError('cell requires count,kv|least|rr,pages,batch,budget with batch <= budget')
    return result


def parse(argv):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind',choices=('weka','qwen','polaris','ouro','packed'),
                        help='packed reads one training step of grouped JSONL lengths')
    parser.add_argument('source',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--expected',action='append',help='SHA256 of each file in input order')
    parser.add_argument('--start',type=int,default=0,help='zero based tree, line or group')
    parser.add_argument('--count',type=int,required=True)
    parser.add_argument('--lanes',type=int,help='each group waits for the previous group on its lane')
    parser.add_argument('--step',type=int,help='Ouro step number')
    parser.add_argument('--speed',type=int,default=1,help='integer divisor of input gaps')
    parser.add_argument('--private',action='store_true',help='erase all shared page labels')
    parser.add_argument('--cell',action='append',required=True,type=cell,help='replicas,route,pages,batch,budget')
    parser.add_argument('--slo',nargs=2,type=int,metavar=('FIRST_MS','END_MS'),required=True)
    parser.add_argument('--percent',type=int,default=95)
    parser.add_argument('--package',type=Path,default=HERE.parents[1],help='directory containing bin/servefold-cluster')
    parser.add_argument('--external',type=Path,help='run the BLIS scheduler client instead of ServeFold')
    parser.add_argument('--graph23',action='store_true',help='advance a built-in dependency graph between observations and elide private suffixes')
    parser.add_argument('--labels23',action='store_true',help='number POLARIS shared pages via sorted neighbors')
    parser.add_argument('--paths23',action='store_true',help='merge consecutive WEKA page labels at path boundaries')
    a=parser.parse_args(argv)
    if a.paths23 and (a.kind!='weka' or a.private or a.external):
        parser.error('--paths23 requires WEKA with shared labels and the built-in engine')
    if a.labels23 and (a.kind!='polaris' or a.private):
        parser.error('--labels23 requires POLARIS with shared page labels')
    if a.graph23 and a.external:
        parser.error('--graph23 is only available for the built-in engine')
    rl=a.kind in ('ouro','polaris','packed')
    if rl!=(a.lanes is not None) or (rl and (a.lanes<1 or a.speed!=1)):
        parser.error('positive --lanes only for rollouts, --speed only for timed traces')
    if (a.kind=='ouro')!=(a.step is not None):
        parser.error('--step is required only for Ouro')
    if a.start<0 or min(a.count,a.speed,*a.slo)<1 or not 1<=a.percent<=100 or len(set(a.cell))!=len(a.cell):
        parser.error('invalid window, deadline, rate or repeated cell')
    return a


def simulate(a,out,pkg):
    for i in range(len(a.cell)):
        (out/f'c{i}').mkdir()
    if a.external:
        command=[str(a.external.resolve()),*(','.join(map(str,c)) for c in a.cell)]
        subprocess.run(command,cwd=out,check=True)
        return digest(a.external)
    exe=pkg/'bin/servefold-cluster'
    for i,(m,route,p,b,q) in enumerate(a.cell):
        cmd=[str(exe),'trace.kvt','1','0','position',str(ROUTES[route]),'kv-live-fast23' if a.graph23 else 'kv-live-step','0','0',
             'interaction.txt',f'c{i}/requests.csv','--online20','builtin',f'c{i}/decisions.csv','-']
        payload=' '.join(map(str,[1,m,*([b,q,p,0]*m)]))+'\n'
        with (out/f'c{i}/engine.json').open('w') as stream:
            subprocess.run(cmd,cwd=out,input=payload,text=True,stdout=stream,check=True)
    return digest(exe)


def tables(folder,n):
    # Preserve dispatch order, sort responses by source identity.
    for name,fields in FIELDS.items():
        cols=fields.split()
        with (folder/(name+'.csv')).open() as f:
            rows=[tuple(int(r[k]) for k in cols) for r in csv.DictReader(f)]
        if sorted(r[0] for r in rows)!=list(range(n)):
            raise ValueError(f'{name} has missing or repeated IDs')
        if name=='requests':
            rows.sort()
        path=folder/(name+'.common.csv')
        with path.open('w',newline='') as f:
            w=csv.writer(f)
            w.writerow(cols)
            w.writerows(rows)
        yield rows,digest(path)


def score(a,index,jobs,folder):
    n=len(jobs)
    (rows,h),(moves,k)=tables(folder,n)
    first=[]
    end=[]
    joint=[]
    groups={}
    tt,ee=[v*1000000 for v in a.slo]
    for r,job in zip(rows,jobs,strict=True):
        i,worker,t,admit,f,e,hit,preempt,cost=r
        release=max([job.root]+[rows[j][5]+d for j,d in job.deps])
        if t!=release or not t<=admit<=f<=e or hit+cost<job.prompt+job.output-1:
            raise ValueError(f'causality or accounting mismatch at {job.key}')
        first.append(f-t)
        end.append(e-t)
        joint.append(max((f-t)*a.slo[1],(e-t)*a.slo[0]))
        groups.setdefault(job.group,[]).append(i)
    for i,t,s,proposal,actual,visible,pending in moves:
        if proposal!=actual or actual!=rows[i][1] or t!=s or t!=rows[i][2] or min(visible,pending)<0:
            raise ValueError(f'inconsistent dispatch for {jobs[i].key}')
    ok={i for i in range(n) if first[i]<=tt and end[i]<=ee}
    need=(a.percent*n+99)//100
    span=max(r[5] for r in rows)
    q=(9*n-1)//10
    weight=a.slo[1]
    boundary=sorted(joint)[need-1]
    cut=(boundary+weight-1)//weight
    group_complete=[max(rows[i][5] for i in ids) for ids in groups.values()]
    slow=max(range(n),key=end.__getitem__)
    info=dict(cell=a.cell[index],good=len(ok),eligible=len(ok)>=need,ttft90=sorted(first)[q],
              end90=sorted(end)[q],drain=span,fee_machine_ns=a.cell[index][0]*span,
              joint_first_ns=cut,boundary_ids=[i for i,x in enumerate(joint) if x==boundary],
              slowest=[jobs[slow].key,end[slow]],groups=len(groups),
              complete_groups=sum(all(i in ok for i in ids) for ids in groups.values()),
              group_finish90=sorted(group_complete)[(9*len(groups)-1)//10],
              hit=sum(r[6] for r in rows),preempt=sum(r[7] for r in rows),
              computed=sum(r[8] for r in rows),requests=h,decisions=k)
    return info,ok,rows


def compare(jobs,x,y):
    old,prior=x
    new,current=y
    def keys(ids):
        return [jobs[i].key for i in sorted(ids)]
    send=[i for i,r in enumerate(prior) if r[2]!=current[i][2]]
    route=[i for i,r in enumerate(prior) if r[1]!=current[i][1]]
    delta=[(b[5]-b[2])-(a[5]-a[2]) for a,b in zip(prior,current,strict=True)]
    worst=max(range(len(delta)),key=delta.__getitem__)
    return dict(lost=keys(old-new),recovered=keys(new-old),changed_send=len(send),changed_route=len(route),
                first_send=keys(send[:1]),first_route=keys(route[:1]),worst=[jobs[worst].key,delta[worst]])


def cli(argv=None):
    a=parse(argv)
    out=a.output.resolve()
    out.mkdir(parents=True)
    pkg=a.package.resolve()
    t=time.monotonic_ns()
    jobs,meta=reader['prepare'](a,pkg,out)
    pages=max((r.prompt+r.output+14)//16 for r in jobs)
    if any(c[2]<pages for c in a.cell):
        raise ValueError(f'at least {pages} usable pages per replica required')
    with (out/'ids.csv').open('w',newline='') as f:
        w=csv.writer(f)
        w.writerow(('id','external','group','root_ns','prompt','output','parents'))
        for i,r in enumerate(jobs):
            w.writerow((i,r.key,r.group,r.root,r.prompt,r.output,len(r.deps)))
    meta['ids']=digest(out/'ids.csv')
    ready=time.monotonic_ns()
    program=simulate(a,out,pkg)
    done=time.monotonic_ns()
    cells=[]
    for i in range(len(a.cell)):
        info,ok,rows=score(a,i,jobs,out/f'c{i}')
        if i==0:
            baseline=ok,rows
        else:
            info['versus_first']=compare(jobs,baseline,(ok,rows))
        cells.append(info)
    feasible=[i for i,x in enumerate(cells) if x['eligible']]
    def rank(i):
        return cells[i]['fee_machine_ns'],cells[i]['end90'],i
    chosen=min(feasible,key=rank,default=None)
    best=min(range(len(cells)),key=lambda i:(-cells[i]['good'],cells[i]['end90'],cells[i]['fee_machine_ns'],i))
    answer=dict(source=meta,slo_ms=a.slo,percent=a.percent,cells=cells,selected=chosen,reference=best)
    path=out/'decision.json'
    path.write_text(json.dumps(answer,indent=2)+'\n')
    receipt=dict(engine='blis-client' if a.external else 'servefold',binary=program,reader=digest(HERE/'inputs.py'),
                 cli=digest(Path(__file__)),answer=digest(path),prepare=ready-t,client=done-ready,
                 score=time.monotonic_ns()-done)
    if a.graph23:receipt['method']='kv-live-fast23'
    if a.paths23:receipt['paths23']=True
    if a.labels23:receipt['labels23']=True
    (out/'timing.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print(json.dumps(dict(requests=len(jobs),selected=chosen,reference=best,answer=receipt['answer'])))


if __name__=='__main__':
    cli()
