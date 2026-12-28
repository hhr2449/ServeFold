"""Adjacent hidden-length intervention counterexample for the public Dispatch API."""
import csv
import json
from pathlib import Path
import runpy
import sys
import servefold as sf

lib=runpy.run_path(str(Path(__file__).with_name('campaign.py')))
policy,resources,read=lib['Online'],lib['resources'],lib['rows']

def generate(src,first,second):
    with src.open('x',newline='') as f:
        w=csv.writer(f)
        w.writerow(('arrival_ns','input_length','output_length','prefix'))
        w.writerow((0,129,first,'1 2 3 4 5 6 7 8'))
        w.writerow((11_000_000,145,second,'1 2 3 4 5 6 7 8 9'))

def metrics(root):
    rows=sorted(read(root/'requests.csv'),key=lambda r:int(r['id']))
    end=[int(r['finish'])-int(r['send']) for r in rows]
    return dict(good=sum(x<=5_000_000_000 and int(r['first'])-int(r['send'])<=250_000_000
                    for x,r in zip(end,rows)),latencies=end,p90=max(end),
                hit=int(rows[1]['hit']),locations=[int(r['instance']) for r in rows])

def main(trace,out):
    prior=lib['train'](read(trace))
    report={}
    identity=None
    for name,a,b in (('short',2,100),('long',990,100),('adjacent',990,99)):
        d=out/name
        d.mkdir(parents=True,exist_ok=True)
        src=d/'trace.csv'
        if not src.exists():
            generate(src,a,b)
        for place in (0,1):
            dest=d/str(place)
            cfg=resources(2)
            if not dest.exists():
                if name=='short' and place==0:
                    # Evaluate the policy at the actual dispatch. Freeze its answer
                    # then use factual KV in this arm, to guarantee both choices.
                    choice=policy(prior,out/'proxy')
                    def probe(v):
                        choice(v)
                        return 0
                    sf.online(cfg,trace=src,out=dest,policy=probe,views=True)
                else:
                    cfg['route']='kv'
                    sf.online(cfg,trace=src,out=dest,views=True,
                              override=dict(id=1,instance=1) if place else None)
            views=(dest/'views.jsonl').read_bytes()
            if identity is None:
                identity=views
            assert identity==views
        x,y=metrics(d/'0'),metrics(d/'1')
        assert x['locations']==[0,0] and y['locations']==[0,1] and (x['hit'],y['hit'])==(128,0)
        pick=min((0,1),key=lambda j:(-(x,y)[j]['good'],(x,y)[j]['p90']))
        report[name]=dict(kv=x,alternate=y,best=pick)
        print(name,x,y,pick,flush=True)
    verdict=lib['load'](out/'proxy/choice.json')
    report.update(views=[json.loads(line) for line in identity.splitlines()],choice=verdict)
    lib['save'](out/'result.json',report)
    assert report['short']['best']==0 and report['long']['best']==1
    assert report['long']['kv']['latencies'][0]==5_000_007_155
    assert report['adjacent']['kv']['latencies'][0]==4_999_966_911
    print('decision',verdict['chosen'],verdict['offer']['cheap'])

if __name__=='__main__':
    main(*map(Path,sys.argv[1:]))
