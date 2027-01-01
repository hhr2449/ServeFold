"""Search static round-robin pools with whole-model or fixed-stage pricing."""
import argparse
import csv
from fractions import Fraction
from itertools import product
import json
from pathlib import Path
import struct
import sys

if __name__ == '__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))
import replay22
from ingest20 import ingest
from api18 import load_config
from workload import digest, pack_csv

ROOT = Path(__file__).resolve().parents[1]


def _integer(x, key, high=2147483647):
    if type(x) is not int or not 1<=x<=high:
        raise ValueError(f'{key} must be a positive integer <= {high}')
    return x


def _domain(plan,key,high):
    seq = plan[key]
    if not isinstance(seq,list) or not seq or len(set(seq))!=len(seq):
        raise ValueError(f'{key} needs unique positive values')
    return [_integer(x,key,high) for x in seq]


def _read(path):
    old = csv.field_size_limit()
    try:
        csv.field_size_limit(max(old,11*16384))
        with path.open(newline='') as f:
            return list(csv.DictReader(f))
    finally:
        csv.field_size_limit(old)


def _prepare(config, cfg, out):
    extra = set(cfg)-{'trace','format','start','limit','speed','stretch','replicas','batches',
                      'budgets','pages','fees','tp','queries'}
    if extra:
        raise ValueError(f'unknown sweep options {sorted(extra)}')
    if not cfg['queries']:
        raise ValueError('expected at least one query')
    for name,q in cfg['queries'].items():
        if set(q)-{'goal','ttft_ns','max_gpus','exhaustive','min_goodput_rps'} or not name:
            raise ValueError('expected a named search goal with optional limits')
        if q['goal'] not in ('min_gpus','throughput_per_gpu'):
            raise ValueError('goal must be min_gpus or throughput_per_gpu')
        if q['goal']=='min_gpus' or 'ttft_ns' in q:
            _integer(q.get('ttft_ns'),'ttft_ns',2**63-1)
        if 'max_gpus' in q:
            _integer(q['max_gpus'],'max_gpus')
        if 'min_goodput_rps' in q:
            _integer(q['min_goodput_rps'],'min_goodput_rps')
        if type(q.get('exhaustive',False)) is not bool:
            raise ValueError('exhaustive must be boolean')
    tp = _integer(cfg['tp'],'tp')
    pages = _integer(cfg['pages'],'pages')
    fees = (config.parent/cfg['fees']).resolve() if 'fees' in cfg else None
    if fees is not None and tp!=2:
        raise ValueError('published H200 pricing requires TP2')
    widths = sorted(_domain(cfg,'replicas',4))
    grid = [(b,t,pages) for b,t in product(_domain(cfg,'batches',2048),_domain(cfg,'budgets',2147483647))]
    stretch = _integer(cfg.get('stretch',1),'stretch')
    src = config.parent/cfg['trace']
    out.mkdir(parents=True)
    ingest(src,out/'input',**{k:cfg[k] for k in ('format','start','limit','speed') if k in cfg})
    rows = _read(out/'input/trace.csv')
    if len(rows)<max(widths):
        raise ValueError('each replica must receive a request')
    for r in rows:
        r['arrival_ns'] = int(r['arrival_ns'])*stretch
        if r['arrival_ns']>2**63-1:
            raise ValueError('arrival exceeds signed nanoseconds')
        length = int(r['input_length'])+int(r['output_length'])
        if (length+14)//16>pages or (fees and length>40960):
            raise ValueError('request exceeds the pool or model context')
    return rows,widths,grid,tp,fees


def _level(out,rows,replicas,grid,fees):
    """A single grid call per active replica. Keep a global physical ID in every row."""
    folder = out/f'r{replicas}'
    folder.mkdir()
    tables = [[] for _ in grid]
    for lane in range(replicas):
        users = rows[lane::replicas]
        src,packed = folder/f'part{lane}.csv',folder/f'part{lane}.kvt'
        with src.open('w',newline='') as fp:
            w = csv.DictWriter(fp,list(users[0]))
            w.writeheader()
            w.writerows(users)
        pack_csv(src,packed,True,ROOT/'bin/servefold',first_send_ns=users[0]['arrival_ns'])
        def receive(index,buf,stats):
            if stats['done']!=len(users) or stats['clipped_total']:
                raise ValueError('incomplete or out-of-domain replay')
            if stats['delivered']!=sum(int(t['output_length']) for t in users):
                raise ValueError('delivered token count differs from trace')
            for local,s,a,f,e,h,p in struct.iter_unpack('<7q',buf):
                i = local*replicas+lane
                if rows[i]['arrival_ns']!=s or not s<=a<=f<=e:
                    raise ValueError(f'arrival or completion mismatch at {i}')
                tables[index].append((i,s,a,f,e,h,p))
        replay22.run(packed,len(users),grid,receive,fees=fees,
                     algorithm='native-span' if fees else 'step')
    evidence = {}
    for (b,t,_),records in zip(grid,tables):
        name = f'r{replicas}-b{b}-q{t}'
        records.sort()
        if [r[0] for r in records]!=list(range(len(rows))):
            raise ValueError('physical ID set changed')
        path = folder/(name+'.csv')
        with path.open('w',newline='') as f:
            w = csv.writer(f)
            w.writerow(replay22.FIELDS)
            w.writerows(records)
        evidence[name] = (records,digest(path))
    return evidence


def _assess(name,records,sha,outputs,gpus,query):
    duration = max(row[4] for row in records)
    first = sum(f-s for i,s,a,f,e,h,p in records)
    end = sum(e-s for i,s,a,f,e,h,p in records)
    limit = query.get('ttft_ns')
    good = [i for i,s,a,f,e,h,p in records if limit is None or f-s<=limit]
    status = 'feasible'
    if limit is not None and first>len(outputs)*limit:
        status = 'mean_ttft_exceeded'
    elif len(good)*10**9<query.get('min_goodput_rps',0)*duration:
        status = 'below_min_goodput'
    tokens = sum(outputs[i] for i in good)
    score = ((gpus,-Fraction(tokens,duration),end) if query['goal']=='min_gpus' else
             (Fraction(gpus*duration,sum(outputs)),))
    result = dict(config=name,status=status,
                  gpus=gpus,duration_ns=duration,sum_first_ns=first,sum_e2e_ns=end,
                  output_tokens=sum(outputs),good=len(good),good_tokens=tokens,rows_sha256=sha)
    return result,score if status=='feasible' else None


def run(config,out):
    """Run one finite study. Reuse covers only preceding observations in the same call."""
    config,out = Path(config).resolve(),Path(out).resolve()
    cfg = load_config(config)
    rows,widths,grid,tp,fees = _prepare(config,cfg,out)
    outputs = [int(r['output_length']) for r in rows]
    identity = dict(config=digest(config),source=digest(config.parent/cfg['trace']),
                    scorer=digest(Path(__file__)),grid=digest(ROOT/'bin/libsfgrid22.so'),
                    packer=digest(ROOT/'bin/servefold'),input=digest(out/'input/trace.csv'),
                    ids=digest(out/'input/ids.csv'),clock='stages' if fees is None else 'h200_tp2')
    if fees:
        identity['price'] = digest(fees)
    levels,answers = {},{}
    for key,q in cfg['queries'].items():
        ledger,scores = [],{}
        for m in widths:
            cards = m*tp
            cause = None
            if cards>q.get('max_gpus',max(widths)*tp):
                cause = 'card_limit'
            elif q['goal']=='min_gpus' and scores and not q.get('exhaustive'):
                cause = 'strictly_more_cards'
            if cause:
                ledger.extend(dict(config=f'r{m}-b{b}-q{t}',gpus=cards,status=cause,source='not_run')
                              for b,t,_ in grid)
                continue
            mode = 'reuse' if m in levels else 'execute'
            if m not in levels:
                levels[m] = _level(out,rows,m,grid,fees)
            for name,(records,sha) in levels[m].items():
                row,score = _assess(name,records,sha,outputs,cards,q)
                ledger.append(dict(row,source=mode))
                if score is not None:
                    scores[name] = score
        best = min(scores.values(),default=None)
        winners = [k for k,v in scores.items() if v==best]
        answers[key] = dict(query=q,winners=winners,decision='optimal' if winners else 'infeasible',
                            counts={x:sum(r['source']==x for r in ledger) for x in ('execute','reuse','not_run')},
                            ledger=ledger)
    result = dict(schema='ServeFold.sweep23/1',requests=len(rows),tp=tp,identity=identity,
                  pages=cfg['pages'],queries=answers)
    (out/'search.json').write_text(json.dumps(result,indent=2)+'\n')
    return result


def cli(argv):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('config',type=Path)
    p.add_argument('out',type=Path)
    a=p.parse_args(argv)
    print(json.dumps(run(a.config,a.out)))


if __name__=='__main__':
    cli(sys.argv[1:])
