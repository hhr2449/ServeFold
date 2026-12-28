"""Local CSV/KVT1 import for ServeFold. Optionally append to a native mixed study."""
import argparse
import csv
import hashlib
import json
import shutil
from pathlib import Path

def sequence(row,key,size):
    raw=row.get(key) or ''
    if not raw: return []
    values=list(map(int,raw.split()))
    if len(values)!=size or any(t<0 or t>=1<<64 for t in values):
        raise ValueError(f"{row['id']} needs {size} uint64 values in {key}")
    return values

def records(path,start,n):
    if path.suffix.lower()=='.kvt':
        from kvt_input import read_kvt
        for i,t,p,d,segments in read_kvt(path,start,n):
            yield i,dict(id=str(i),arrival_ns=t,prompt=p,output=d),segments
        return
    with path.open(encoding='utf-8-sig',newline='') as f:
        rows=csv.DictReader(f)
        required={'id','arrival_ns','prompt','output'}
        optional={'tenant','model','tokens','generated','prefix','prefix_tokens'}
        keys=rows.fieldnames or []
        if not required<=set(keys) or set(keys)-required-optional or len(keys)!=len(set(keys)):
            raise ValueError('CSV requires id,arrival_ns,prompt,output and only supported optional columns')
        for i,row in enumerate(rows):
            if i<start: continue
            if None in row or None in row.values(): raise ValueError(f'CSV row {i} has missing or extra fields')
            count=int(row.get('prefix_tokens') or 0)
            name=row.get('prefix') or ''
            if count<0 or bool(name)!=bool(count) or (count and row.get('tokens')) or count>int(row['prompt']):
                raise ValueError(f'CSV row {i} needs a named prefix and valid length, or explicit tokens')
            yield i,row,[(name,count)] if count else []
            if n is not None and i+1==start+n: break

def replies(logical,d,limit,first,actual,width=4,accept=2):
    # The plan is private. Only P retirement can reveal a one-token result.
    yield f'plan {logical} 0 {width} {accept} {1000000 if d==1 else 0} 714 {first}'
    done=1
    while done<d:
        grant=min(width,limit-done)
        matches=min(accept,grant)
        emit=min(d-done,matches+int(matches<grant))
        labels=actual[done:done+emit]
        done+=emit
        stop=emit if done==d else 0
        yield ' '.join(map(str,['reply',logical,0,matches,stop,*labels]))

def lines(path):
    return path.read_text(encoding='ascii').splitlines()

def put(path,values):
    with path.open('x',encoding='ascii',newline='\n') as f:
        for line in values: print(line,file=f)

def convert(path,out,start=0,n=None,*,mix=None,ceiling=4097,offset_ns=0,tenant=0,model=0,
            width=4,accept=2,label_base=1<<61,external_limit_ns=None,stable_input=False):
    path,out=Path(path),Path(out)
    if external_limit_ns is not None and (type(external_limit_ns) is not int or not 0<external_limit_ns<1<<63):
        raise ValueError('external limit must be positive signed int64 nanoseconds')
    binary=path.suffix.lower()=='.kvt'
    if binary and n is None: raise ValueError('KVT requires a bounded --count')
    if start<0 or (n is not None and n<1) or offset_ns<0 or width<1 or not 0<=accept<=width:
        raise ValueError('invalid slice, time offset or generation width')
    if stable_input:
        from stable_input import canonical_rows,layout,save_identity
        data=canonical_rows(records,path,start,n)
    else:
        data=list(records(path,start,n))
    if not data or (n is not None and len(data)!=n): raise ValueError('incomplete input interval')
    origin=int(data[0][1]['arrival_ns'])
    if mix:
        mix=Path(mix)
        jobs=lines(mix/'lag.pd')
        flow=lines(mix/'lag.flow')
        steps=lines(mix/'retire.steps')
        templates=lines(mix/'templates.txt')
    else:
        jobs=['1 1 0 1']
        flow=['0']
        steps=[]
        templates=[]
    # In ServeFold the generated follow IDs follow all base requests.
    base=len(jobs)-1
    if mix:
        follow=sum(row.startswith('follow ') for row in flow)
        if len(templates)!=base+follow: raise ValueError('mix templates disagree with jobs and follow')
        original=templates[base:]
        del templates[base:]
        for k,s in enumerate(steps):
            kind,j,rest=s.split(' ',2)
            if int(j)>=base:
                steps[k]=f'{kind} {int(j)+len(data)} {rest}'
    if stable_input:
        mapping=layout(jobs,flow,data)
    observed=[]
    prev=origin
    shared={}
    ids=set()
    # Disjoint private row slots and shared segments. Never renumber earlier
    # prompts based on labels seen later in a trace.
    if not 1<<32 <= label_base <= (1<<64)-(1<<62):
        raise ValueError('label base outside the synthetic uint64 range')
    shared_start=key_base=label_base+(1<<61)
    suffixes={}
    explicit=set()
    for index,row,segments in data:
        i=base+len(observed)
        slot=start+len(observed) if stable_input else index
        request=str(row['id'])
        if not request.strip() or request in ids: raise ValueError(f'empty or duplicate id at row {index}')
        ids.add(request)
        t,p,d=map(int,(row['arrival_ns'],row['prompt'],row['output']))
        a=int(row.get('tenant') or tenant)
        b=int(row.get('model') or model)
        if not 1<=p<=262144 or not 1<=d<=ceiling or min(t,a,b)<0 or t<prev:
            raise ValueError(f'row {index} exceeds prompt/output limits or violates chronological order')
        prev=t
        at=t-origin+offset_ns
        given=sequence(row,'tokens',p)
        actual=sequence(row,'generated',d)
        explicit.update(x for seq in (given,actual) for x in seq if x>=label_base)
        prompt=given.copy()
        for label,size in segments:
            count=size*16 if binary else size
            if label not in shared:
                shared[label]=(key_base,count)
                key_base+=count
            first,length=shared[label]
            if length!=count: raise ValueError(f'prefix {label} has inconsistent lengths')
            prompt.extend(range(first,first+length))
        reused=len(prompt) if segments else 0
        if len(prompt)<p:
            private=label_base+(slot<<20)
            if private+p>shared_start: raise ValueError('private label space exhausted')
            suffixes[slot]=(len(prompt),p)
            prompt.extend(range(private+len(prompt),private+p))
        jobs.append(f'{i} -1 {at} {p} {ceiling}')
        templates.append(f'-1 0 {p} {ceiling} 0 0')
        flow.append(f'task {i} {i} {a} {b}')
        # Only the historical offline scoring convention depends on final length.
        due=external_limit_ns
        if due is None:
            launches=(p+32767)//32768
            due=2*(launches*10000+1000*p+p*(p+1)//2)
            if d>1: due+=2*(10000+50000*((p+15)//16)+(d-1)*(11000+p)+(d-1)*d//2)
        flow.append(f'slo {i} {i} {due} {due}')
        steps.append(f'tokens {i} '+' '.join(map(str,prompt)))
        steps.extend(replies(i,d,ceiling,actual[0] if actual else slot+10000,actual,width,accept))
        observed.append([i,request,index,t,at,p,d,a,b,reused,int(bool(given)),int(bool(actual)),
                         int(bool(row.get('tenant'))),int(bool(row.get('model')))])
    if key_base>1<<64: raise ValueError('shared label space exhausted')
    for token in sorted(explicit):
        slot,pos=divmod(token-label_base,1<<20)
        begin,end=suffixes.get(slot,(0,0))
        if shared_start<=token<key_base or begin<=pos<end:
            raise ValueError(f'explicit token {token} overlaps synthetic prompt labels, choose another --label-base')
    if mix: templates.extend(original)
    out.mkdir(parents=True)
    put(out/'templates.txt',templates)
    put(out/'jobs.pd',jobs)
    put(out/'rules.flow',flow)
    put(out/'retire.steps',steps)
    with (out/'observed.csv').open('x',encoding='utf-8',newline='') as f:
        wr=csv.writer(f)
        wr.writerow('id source_id source_row source_ns arrival_ns prompt output tenant model prefix_tokens explicit_prompt explicit_output supplied_tenant supplied_model'.split())
        wr.writerows(observed)
    checksum=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1<<20),b''): checksum.update(chunk)
    fingerprint=checksum.hexdigest()
    meta=dict(input=path.name,sha256=fingerprint,format='KVT1' if binary else 'CSV',
              start=start,count=len(data),time_unit='ns',length_unit='tokens',origin_ns=origin,offset_ns=offset_ns,
              ceiling=ceiling,base_requests=base,shared='complete KVT prefix runs' if binary else 'named prefix or explicit tokens',
              observed=['source_id','arrival time','prompt length','output count'],
              optional='see supplied and explicit columns in observed.csv',
              synthetic=['unsupplied labels, tenants and models','acceptance and stopping schedule','cluster prices',
                         'deadlines','all seed jobs, scores, tools and dependencies'],
              mix=bool(mix),defaults=dict(tenant=tenant,model=model),width=width,accept=accept,
              label_base=label_base)
    meta['external_slo']=dict(mode='offline_length' if external_limit_ns is None else 'fixed',
                              limit_ns=external_limit_ns)
    meta['requested_count']=n
    common=dict(templates='templates.txt',cluster='cluster.cfg',jobs='jobs.pd',rules='rules.flow',
                steps='retire.steps',host_pages=2048,draft_ns=1000)
    if mix:
        shutil.copyfile(mix/'paths.txt',out/'paths.txt')
        common.update(host_pages=4,draft_ns=1,topology='paths:paths.txt')
        cfg=lines(mix/'cluster.cfg')
        cfg[1:3]=['16384 1 0 0 16 16']*2
        cfg[3:5]=['16384 2 0 0']*2
        runs=dict(local={},demand=dict(cache=['demand',1,0,0,'copy']),
                  prefetch=dict(cache=['prefetch',1,0,0,'copy']))
    else:
        cfg=['2 2 10000 50000 1 1 least']+['16384 1 10000 1000 32768 32768']*2+['16384 4 10000 1000']*2+['1']
        runs=dict(least={})
    put(out/'cluster.cfg',cfg)
    provenance = dict(source="source.json", observed="observed.csv")
    if stable_input:
        save_identity(out,mapping,provenance,meta)
    # Lock the imported request layout, while leaving injected rule/step variants explicit.
    bound = dict(templates=common['templates'], jobs=common['jobs'], observed=provenance['observed'])
    if stable_input:
        bound['identity'] = provenance['identity']
    meta['bindings_sha256'] = {name:hashlib.sha256((out/filename).read_bytes()).hexdigest()
                               for name,filename in bound.items()}
    for name,item in [('source',meta),('study',dict(common=common,runs=runs,provenance=provenance))]:
        (out/(name+'.json')).write_text(json.dumps(item,indent=2)+'\n',encoding='ascii')
    return out/'study.json'

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--mix',type=Path,help='optional directory with lag.pd, lag.flow and mixed seed inputs')
    parser.add_argument('--external-limit-ns',type=int,help='fixed model and end limit for each imported root')
    parser.add_argument('--stable-input',action='store_true',help='canonical CSV order and append-stable identities')
    for name,default in [('start',0),('count',None),('ceiling',4097),('offset-ns',0),('tenant',0),('model',0),
                         ('width',4),('accept',2),('label-base',1<<61)]:
        parser.add_argument('--'+name,type=int,default=default)
    args=vars(parser.parse_args())
    args['n']=args.pop('count')
    print(convert(**args))
