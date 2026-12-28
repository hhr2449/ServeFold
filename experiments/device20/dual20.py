"""Two TP1 workers, independent engines, asynchronous reports to one monotonic sender."""
import multiprocessing as mp
from multiprocessing.connection import wait
import sys,time,hashlib,json,os
from pathlib import Path
from time import perf_counter_ns as now
from cases20 import warm,workload,tokens
from worker20 import Worker, save

def child(alias,c,folder):
    w=Worker(alias)
    save(folder/f'meta-{alias}.json',w.meta)
    for case in warm():save(folder/f'{alias}-{case[0]}.json',w.single(*case))
    c.send(('ready',now()))
    while True:
        setup=c.recv()
        if setup is None:break
        name,cap,rows=setup
        w.begin(name,cap,rows,True)
        c.send(('start',now()))
        end=None
        while True:
            active=w.engine.has_unfinished_requests()
            if not active and end is None:c.poll(None)
            while end is None and c.poll():
                item=c.recv()
                if type(item)==tuple:
                    end,=item
                else:
                    w.add(item)
            if w.engine.has_unfinished_requests():
                done=w.step()
                snap=w.snapshot()
                c.send(('tick',now(),snap,done))
            elif end is not None:
                save(folder/f'{name}-{alias}.json',w.finish(end))
                c.send(('end',now()))
                break
    save(folder/f'exit-{alias}.json',dict(time=now(),status=w.status()))
    c.close()

def barrier(pipes,msg):
    for pipe in pipes:
        if not pipe.poll(300):raise TimeoutError(msg)
        event=pipe.recv()
        assert event[0]==msg,event

def run(pipes,folder,name,rows,cap,policy,override=None):
    for c in pipes:c.send((name,cap,rows))
    barrier(pipes,'start')
    active=[set(),set()]
    prefix=[{},{}]
    snap=[0,0]
    rid=[None]*len(rows)
    decisions=[];signals=[];ends=set()
    def update(c):
        j=pipes.index(c)
        value=c.recv()
        tick=now()
        if value[0]=='end':
            ends.add(j)
            assert not active[j]
            return
        _,stamp,keys,done=value
        snap[j]=stamp
        prefix[j]=keys
        for i in done:active[j].remove(i)
        signals.append([tick,j,stamp,keys,done])
    base=now()
    for i,(t,p,d,key) in enumerate(rows):
        while now()<base+t:
            for pipe in wait(pipes,timeout=max(0,(base+t-now())/1e9)):
                update(pipe)
        for pipe in pipes:
            while pipe.poll():update(pipe)
        visible=[v.get(key,0) for v in prefix]
        load=list(map(len,active))
        if policy=='rr':j=i%2
        elif policy=='least':j=min(range(2),key=lambda h:load[h])
        else:j=min(range(2),key=lambda h:(-visible[h],load[h]))
        target=override if i==2 and override is not None else j
        sent=now()
        pipes[target].send(i)
        active[target].add(i)
        rid[i]=target
        decisions.append(dict(id=i,planned=base+t,sent=sent,returned=now(),sample=snap[:],visible=visible,
                              active=load,proposed=j,actual=target,action='override' if target!=j or (i==2 and override is not None) else 'policy',
                              token_digest=hashlib.sha256(json.dumps(tokens(i,p,key)).encode()).hexdigest()))
    for c in pipes:c.send((base,))
    while len(ends)<len(pipes):
        waiting=[c for j,c in enumerate(pipes) if j not in ends]
        ready=wait(waiting,timeout=90)
        if not ready:raise TimeoutError(name)
        for c in ready:update(c)
    save(folder/f'{name}.json',dict(name=name,pages=cap,base=base,end=now(),policy=policy,decisions=decisions,
                                    reports=signals,override=override))
    print(name,len(signals),[rid.count(j) for j in range(2)],now()-base,flush=True)
    return rid

def main(aliases,folder):
    assert len(set(aliases))==2
    ctx=mp.get_context('spawn')
    pipes=[];procs=[]
    for a in aliases:
        p,c=ctx.Pipe()
        proc=ctx.Process(target=child,args=(a,c,folder))
        proc.start()
        c.close()
        pipes.append(p);procs.append(proc)
    try:
        barrier(pipes,'ready')
        for stress,cap in [(False,288),(True,144)]:
            rows=workload(7,stress)
            for policy in ['rr','least','kv']:
                owners=run(pipes,folder,f'{cap}-{policy}',rows,cap,policy)
                if policy=='least' and stress:other=1-owners[2]
            if stress:run(pipes,folder,f'{cap}-changed',rows,cap,'least',other)
        for c in pipes:c.send(None)
        for p in procs:
            p.join(60)
            assert p.exitcode==0
        save(folder/'done.json',dict(aliases=aliases,stamp=now(),source=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()))
    finally:
        for c in pipes:c.close()
        for p in procs:
            if p.is_alive():p.terminate()
            p.join()

if __name__=='__main__':main(sys.argv[1:3],Path(sys.argv[3]))
