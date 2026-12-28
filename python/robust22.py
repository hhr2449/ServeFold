"""Find one affordable routing policy that meets every historical window's contract."""
from argparse import ArgumentParser
from bisect import bisect_right
from fractions import Fraction
import json,sys
from pathlib import Path
if __name__=='__main__':sys.path.insert(0,str(Path(__file__).resolve().parent))
from price22 import Prices,read,cut,example_price,build
from explore22 import number,budget,HOUR
from workload import digest

INF=(float('inf'),0)
ZERO=(Fraction(0),0)

def edge(x):
    v,s=x
    return [1,0,0] if x==INF else [v.numerator,v.denominator,s]

def inside(a,b):
    return Fraction(*example_price([edge(a),edge(b)]))

class Window:
    def __init__(self,path,width):
        path=Path(path)
        idx=Prices(path)
        if getattr(idx,'max_m',0) and width>idx.max_m:raise ValueError("requested width exceeds saved surface")
        self.index=idx
        self.width=width
        meta=read(path/'result.json')
        files=meta['inputs']
        self.inputs=dict(trace=files['trace'],index=idx.identity,receipt=files['receipt'])
        cmd=meta['command']
        clock=cmd[2].split(':',1)[0] if cmd[2].startswith('@') else ('profile' if 'clock' in files else cmd[2])
        self.model=(files['native'],clock,files.get('clock'),cmd[4],cmd[5],tuple(meta['template']),idx.tp,str(idx.rate))
        self.part=[[] for _ in range(width)]
        for m,i,field in idx.regions:
            if m>width:continue
            w=idx.witness[i]
            a,b=map(cut,w[field])
            for k in range(m,width+1 if field=='spare' else m+1):
                self.part[k-1].append((a,b,i))
        self.starts=[]
        for rows in self.part:
            rows.sort()
            if (not rows or rows[0][0]!=ZERO or rows[-1][1]!=INF or
                any(x[1]!=y[0] for x,y in zip(rows,rows[1:]))):
                raise ValueError("incomplete price coverage")
            self.starts.append([x[0] for x in rows])
    def judge(self,q):
        return Contract(self,q)

class Contract:
    def __init__(self,window,q):
        self.window=window
        idx=window.index
        if set(q)!={'ttft_ns','e2e_ns','criterion','budget'} or q['criterion'] not in ('joint','separate'):
            raise ValueError("need two deadlines, criterion and budget")
        t,e=(number(q[k],k) for k in ('ttft_ns','e2e_ns'))
        g,b=budget(q['budget'],idx.rate)
        if g//idx.tp>window.width:raise ValueError("budget exceeds study width")
        limits=[]
        for i,w in enumerate(idx.witness):
            marginal=idx.accepts(i,t,e,False)
            ok=marginal and (q['criterion']=='separate' or idx.accepts(i,t,e,True))
            limits.append(None if ok else 'union' if marginal else 'marginal')
        self.parts=[]
        self.best=None
        for m,rows in enumerate(window.part,1):
            result=[]
            cards=m*idx.tp
            for a,z,i in rows:
                charge=cards*idx.witness[i]['span_ns']
                failure='cards' if cards>g else 'spend' if charge>b else limits[i]
                if failure is None and (self.best is None or charge<self.best):self.best=charge
                result.append((a,z,i,charge,failure))
            self.parts.append(result)
    def locate(self,m,t):
        h=bisect_right(self.window.starts[m-1],t)-1
        return self.parts[m-1][h]
    def evaluate(self,m,price):
        if not 1<=m<=self.window.width or price<0:raise ValueError("action outside study")
        lo,hi,i,charge,reason=self.locate(m,(price,0))
        return dict(source=i,interval=[edge(lo),edge(hi)],gpu_ns=charge,failure=reason,
                    extra_gpu_ns=charge-self.best if not reason else None)

def policy(m,p):
    return dict(replicas=m,price=[p.numerator,p.denominator])

def choose_grid(contracts,prices):
    """A real finite menu, with legal early rejection across historical windows."""
    best=None
    for m in range(1,contracts[0].window.width+1):
        for p in prices:
            total=0
            for w in contracts:
                _,_,_,cost,fail=w.locate(m,(p,0))
                if fail:break
                total+=cost
            else:
                x=(total,m,p)
                if best is None or x<best:best=x
    return None if best is None else dict(action=policy(*best[1:]),gpu_ns=best[0])

def common(contracts,*,method='jump'):
    if not contracts or method not in ('jump','merge'):raise ValueError("invalid historical query")
    first=contracts[0].window
    if any((c.window.model,c.window.width)!=(first.model,first.width) for c in contracts[1:]):
        raise ValueError("different template, cost, engine or sampling contract")
    cover=[]
    visits=lookups=0
    best=None
    for m in range(1,first.width+1):
        # merge walks every elementary segment using one cursor per window.
        # jump skips unread suffix windows up to the earliest consulted upper cut.
        positions=[0]*len(contracts)
        tables=[c.parts[m-1] for c in contracts]
        t=ZERO
        while t<INF:
            visits+=1
            hi=INF
            if method=='merge':
                for h,tab in enumerate(tables):
                    if tab[positions[h]][1]==t:positions[h]+=1
                    hi=min(hi,tab[positions[h]][1])
            total=0
            worst=0
            for h,(c,tab) in enumerate(zip(contracts,tables)):
                if method=='jump':
                    pos=positions[h]
                    if tab[pos][1]<=t:
                        pos=bisect_right(c.window.starts[m-1],t,lo=pos+1)-1
                        positions[h]=pos
                    hi=min(hi,tab[pos][1])
                _,_,source,cost,why=tab[positions[h]]
                lookups+=1
                if why:
                    label=('reject',h,source,why)
                    break
                total+=cost
                worst=max(worst,cost-c.best)
            else:
                label=('accept',total,worst)
                if best is None or total<best:best=total
            if not t<hi:raise ValueError("broken price partition")
            if cover and cover[-1][0]==m and cover[-1][3]==label:
                cover[-1][2]=hi
            else:cover.append([m,t,hi,label])
            t=hi
    choices=[]
    denied=[]
    ties=[]
    for m,a,b,label in cover:
        point=dict(replicas=m,interval=[edge(a),edge(b)])
        if label[0]=='reject':
            denied.append(dict(point,window=label[1],source=label[2],failure=label[3]))
        else:
            if label[1]==best:ties.append(len(choices))
            choices.append(dict(point,total_gpu_ns=label[1],worst_extra_gpu_ns=label[2]))
    recommendation=None
    validation=[]
    if ties:
        row=choices[ties[0]]
        m=row['replicas']
        p=inside(*map(cut,row['interval']))
        recommendation=policy(m,p)
        validation=[x.evaluate(m,p) for x in contracts]
        if any(x['failure'] for x in validation) or sum(x['gpu_ns'] for x in validation)!=best:
            raise ValueError("representative failed its certificate")
    return dict(status='feasible' if choices else 'infeasible',action=recommendation,
                gpu_ns=best,cost=str(best*first.index.rate/HOUR) if choices else None,
                individual_gpu_ns=[x.best for x in contracts],regions=choices,ties=ties,failures=denied,
                check=validation),dict(segments=visits,lookups=lookups)

def study(folders,questions,width,method='jump'):
    windows=[Window(p,width) for p in folders]
    if not windows or not questions:raise ValueError("need historical windows and contracts")
    evidence={}
    for key,q in questions.items():
        answer,_=common([w.judge(q) for w in windows],method=method)
        evidence[key]=answer
    return dict(schema='ServeFold.cross-window/1',max_replicas=width,model=windows[0].model,
                windows=[w.inputs for w in windows],contracts=questions,decisions=evidence)

def run(plan,out,*,method='jump'):
    """Build cold surfaces by trace. Clocks and templates are common by construction."""
    plan=Path(plan).resolve()
    cfg=read(plan)
    files=cfg.pop('windows')
    questions=cfg.pop('contracts')
    width=number(cfg['max_replicas'],'max_replicas',2147483647)
    if not files or not questions or not width or 'trace' in cfg:
        raise ValueError("need named windows, positive max_replicas and contracts")
    clock=cfg['clock']
    if clock not in ('position','stages'):
        head,sep,name=clock.partition(':') if clock.startswith('@') else ('','',clock)
        cfg['clock']=head+sep+str((plan.parent/name).resolve())
    out=Path(out)
    out.mkdir(parents=True)
    folders=[]
    for i,trace in enumerate(files.values()):
        file=out/f'input-{i}.json'
        folder=out/f'window-{i}'
        with file.open('x') as f:
            json.dump(dict(cfg,trace=str((plan.parent/trace).resolve())),f,default=str)
        build(file,folder)
        folders.append(folder)
    result=study(folders,questions,width,method)
    result.update(plan=digest(plan),labels=list(files),driver=digest(Path(__file__)))
    with (out/'decisions.json').open('x') as f:json.dump(result,f,indent=1,default=str)
    return result

def cli(argv):
    p=ArgumentParser(description=__doc__)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--index',nargs='+')
    mode.add_argument('--config')
    p.add_argument('--questions')
    p.add_argument('--replicas',type=int)
    p.add_argument('--method',choices=('merge','jump'),default='jump')
    p.add_argument('--out',required=True)
    ns=p.parse_args(argv)
    if ns.config:
        if ns.questions or ns.replicas is not None:p.error("use contracts and max_replicas from the configuration")
        data=run(ns.config,ns.out,method=ns.method)
    else:
        if not ns.replicas or ns.replicas<1 or not ns.questions:p.error("need positive replicas and questions")
        data=study(ns.index,read(Path(ns.questions)),ns.replicas,ns.method)
        with Path(ns.out).open('x') as f:json.dump(data,f,separators=(',',':'),default=str)
    print(json.dumps({k:v['action'] for k,v in data['decisions'].items()}))
    return 0

if __name__=='__main__':sys.exit(cli(sys.argv[1:]))
