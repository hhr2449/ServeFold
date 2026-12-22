"""Regenerate the exact public inputs used by this experiment. No network access."""
from datetime import datetime
from itertools import islice
import json
from pathlib import Path
import sys
import weka

from measure import digest

out=Path('inputs')


def polaris(path, step):
    import pyarrow.parquet as pq
    import numpy as np
    data=pq.read_table(path,columns=['prompt_token_ids','response_token_ids'],use_threads=False)
    labels={}
    dest=out/f'polaris{step}_0.txt'
    with dest.open('w') as f:
        for p,d in zip(data['prompt_token_ids'],data['response_token_ids']):
            p,d=p.values.to_numpy(), d.values.to_numpy()
            buf=np.concatenate([p,d[:-1]]).astype('<i4').tobytes()
            ids=[labels.setdefault(buf[i:i+64],len(labels)) for i in range(0,len(buf)-63,64)]
            print(-1,0,len(p),len(d),0,len(ids),*ids,file=f)
    if step=='0001':
        first_rows(dest,out/'pol64.txt',64)


def first_rows(src,dest,n):
    with src.open() as stream:
        dest.write_text(''.join(islice(stream,n)))


def azure(path):
    with path.open() as f:
        next(f)
        data = [line.strip().split(',') for line in islice(f,16384)]
    for label,start,n in [('azure_code_0',0,16384),('azure64',0,64),('azureburst',0,64),('az0',0,512),('az512',512,512)]:
        first=datetime.fromisoformat(data[start][0])
        with (out/f'{label}.txt').open('w') as f:
            for stamp,p,d in data[start:start+n]:
                t=(datetime.fromisoformat(stamp)-first)
                ns=0 if label=='azureburst' else ((t.days*86400+t.seconds)*1000000+t.microseconds)*1000
                print(-1,ns,int(p),int(d),0,0,file=f)


def math(path):
    steps=json.loads(path.read_bytes())
    for i in (1,185):
        target=out/f'math{i}_0.txt'
        with target.open('w') as f:
            for row in steps[str(i)]:
                print(-1,0,row['input_len'][0],row['output_len'][0],0,0,file=f)
        first_rows(target,out/f'private{i}.txt',512)


def synthetic():
    cases = {
        'low':'-1 0 16 3 0 1 101\n-1 3000000 17 1 0 1 101\n',
        'pressure':'-1 0 16 2 0 0\n-1 0 16 2 0 0\n',
        'start':'-1 0 32 8 0 0\n-1 3000000 64 4 0 0\n',
        'victim':'-1 0 16 1 0 1 101\n-1 0 1 1 0 0\n-1 0 1 1 0 0\n-1 0 17 1 0 1 101\n',
        'wake':'-1 0 13 8 0 1 47\n-1 0 17 1 0 1 47\n',
    }
    for key,text in cases.items():
        (out/f'{key}.txt').write_text(text)


if __name__=='__main__':
    root=Path(sys.argv[1])
    out.mkdir()
    synthetic()
    for step in ('0001','1000'):
        polaris(root/f'step-{step}.parquet',step)
    azure(root/'AzureLLMInferenceTrace_code_1week.csv')
    math(root/'Model_B_math_data.json')
    weka.convert(root/'0000.parquet',out/'weka_holdout.txt')
    for line in Path(__file__).with_name('inputs.sha256').read_text().splitlines():
        sha,name=line.split()
        if digest(name)!=sha:
            raise ValueError(name)
        print(name, sha)
