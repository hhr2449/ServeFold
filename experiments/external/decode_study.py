"""E4b stable-cohort observations, checks and short matched pairs. Run pinned."""
import csv
import json
from pathlib import Path
import sys
from measure import digest, freeze, launch, pairs, save, stats

METHODS = ("original","intervals","summary")
SOURCES = ['code/decode_study.py','code/measure.py','code/decode.cpp','decode','code/native_decode.py',
           'fast/src/disagg_sim/sim.py','fast/src/disagg_sim/hardware.py','fast/src/disagg_sim/workload.py']
PARAMS = dict(block_tokens=16, pages=131072, budget=65536, batch=64, reset_each_batch=True,
              first='single common prefill at t=0', arrival='no later arrivals', shared=False,
              clock='position_ns', output='eight integer fields per request, no ITLs', modes=['R','C','P','S','F'])


def native(out, src):
    freeze(out,SOURCES+[src],dict(input=src,methods=METHODS,limit=64,**PARAMS))
    for mode in METHODS:
        launch(out,['python3','-B','code/native_decode.py',mode,src,out/(mode+'.result')],mode)
    orig, raw, summary = [json.loads((out/(m+'.result')).read_text()) for m in METHODS]
    assert orig['link_transfers']==64
    for r in orig['requests']:
        assert len(r['itls'])==r['output_len']-1
    for s in [raw['cohort'],raw['simultaneous'],*raw['edge_minus_equal_plus']]:
        for r in s['requests']:
            assert len(r['itls'])==r['output_len']-1
            assert sum(r.pop('itls'))==r['finish']-r['first_token']
    for s in [summary['cohort'],summary['simultaneous'],*summary['edge_minus_equal_plus']]:
        for r in s['requests']:
            assert r.pop('itls')==[]
    assert raw==summary
    save(out/'native_check.json',dict(original_steps=orig['decode_steps'], intervals=sum(len(r['itls']) for r in orig['requests']),
                                     aligned=True, edge=[dict(arrival=x['requests'][1]['first_token'],
                                                               admitted=x['requests'][1]['decode_start'],
                                                               done=x['done']) for x in raw['edge_minus_equal_plus']]))
    return summary['cohort']


def decode(mode, src):
    return ['./decode',mode,src,'{dest}/out.csv']


def validate(out, src, cohort):
    freeze(out,SOURCES+[src],PARAMS)
    outputs = []
    metrics = {}
    for mode in PARAMS['modes']:
        dest = out/mode
        dest.mkdir()
        launch(dest,[s.replace('{dest}',str(dest)) for s in decode(mode,src)])
        result = json.loads((dest/'process.stdout').read_text())
        outputs.append(digest(dest/'out.csv'))
        metrics[mode] = result
    assert len(set(outputs))==1
    assert len(set(m['decode_rounds'] for m in metrics.values()))==1
    with (out/'P/out.csv').open() as src_csv:
        first = list(csv.DictReader(src_csv))[:64]
    assert len(first)==len(cohort['requests'])==64
    for row, r in zip(first,cohort['requests']):
        assert int(row['id'])==r['rid'] and int(row['send'])==int(row['admit'])==0
        assert int(row['first'])==r['first_token']==r['decode_start']
        assert int(row['finish'])==r['last_token']==r['finish']
        assert int(row['computed'])==r['prompt_len']+r['tokens_out']-1
        assert r['output_len']==r['tokens_out'] and r['adm_step']==0 and int(row['hit'])==int(row['preempt'])==0
    assert sorted([int(row['id']),int(row['finish'])] for row in first)==sorted(cohort['done'])
    assert sorted(cohort['done'],key=lambda r:(r[1],r[0]))==cohort['done']
    assert max(r['tokens_out'] for r in cohort['requests'])-1==cohort['steps']
    save(out/'validation.json',dict(measures=metrics, csv_sha256=outputs[0], native_rows=64, rows=metrics['P']['n']))
    return outputs[0]


def competition(out, src, result_hash, a, b):
    raw = pairs(out,dict(A=decode(a,src),B=decode(b,src)),SOURCES+[src],PARAMS)
    for row in raw:
        dest = out/row['dest']
        assert digest(dest/'out.csv')==result_hash
        row.update(json.loads((dest/'process.stdout').read_text()))
    save(out/'stats.json',[stats(raw,k) for k in ('wall_ns','cpu_ns','segment_wall_ns','segment_cpu_ns')])


if __name__=='__main__':
    out=Path(sys.argv[1])
    src=sys.argv[2]
    cohort = native(out/'native',src)
    csv_sha256=validate(out/'single',src,cohort)
    for a,b in [('P','F'),('P','S'),('C','P')]:
        competition(out/(a+'-'+b),src,csv_sha256,a,b)
