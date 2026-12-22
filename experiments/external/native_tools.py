"""Full BLIS and AISim entry points, with a separate fixed-clock ServeFold comparator."""
from pathlib import Path
import csv
import json
import struct
import sys
from measure import digest, freeze, launch, save

BLIS_SCENARIO = Path("blis/examplescenarios/gpt-oss-120b-h100-fp4-vllm-tp2.yaml")
SF = 'sf/bin/servefold'
MAX = 2**63-1


def blis(src, dest, batch, budget):
    # Input lengths without shared identities and integral microsecond timestamps.
    config = BLIS_SCENARIO.read_text().replace('max_num_seqs: 256',f'max_num_seqs: {batch}')
    config = config.replace('max_num_batched_tokens: 8192',f'max_num_batched_tokens: {budget}')
    config = config.replace('block_size: 16','block_size: 16\n      async_scheduling: false\n      enable_prefix_caching: false')
    if src.stem=='azureburst':
        config = config.replace('gpu_memory_utilization: 0.92','gpu_memory_utilization: 0.46')
    (dest/'run.yaml').write_text(config)
    (dest/'trace.yaml').write_text('trace_version: 4\ntime_unit: microseconds\nmode: converted\nworkload_seed: 21\n')
    with (dest/'trace.csv').open('w') as f:
        writer = csv.writer(f,lineterminator='\n')
        writer.writerow(('request_id,client_id,tenant_id,slo_class,session_id,round_index,prefix_group,'
                         'prefix_length,streaming,input_tokens,output_tokens,text_tokens,image_tokens,'
                         'audio_tokens,video_tokens,reason_ratio,model,deadline_us,arrival_time_us,'
                         'first_chunk_time_us,last_chunk_time_us,status').split(','))
        for rid, row in enumerate(src.read_text().splitlines()):
            tree,t,p,d,dep,h=map(int,row.split())
            assert (tree,t%1000,dep,h)==(-1,0,0,0)
            writer.writerow([rid,'requests','','',f's{rid}',0,'',0,True,p,d,p,0,0,0,0,'',0,t//1000,0,0,'ok'])
    launch(dest,['./blis-cli','replay','--scenarios',dest,'--scenario','run.yaml',
                 '--trace-header',dest/'trace.yaml','--trace-data',dest/'trace.csv','--timeout','-1'])


def fixed(path):
    # Both tables encode 5 ms per contributing stage. Mixed = 10 ms.
    with path.open('wb') as out:
        out.write(struct.pack('<4q',5_000_000,0,0,0))
        out.write(bytes(4097*8))
        out.write(struct.pack('<q',5_000_000)*(64*4096))


def servefold(src,dest,pages,batch,budget,apc,variant):
    profile=dest/'fixed.bin'
    fixed(profile)
    kvt=dest/'requests.kvt'
    launch(dest,[SF,'--pack',src,kvt,apc],'pack')
    ids=json.loads((dest/'pack.stdout').read_text())['ids']
    mode = '0' if not apc else ('auto' if ids else '82')
    flags = ['--reg=depth','--guard=gap','--join=protect','--width=16384'] if mode=='82' else []
    launch(dest, [SF,kvt,dest/'result',pages,1,mode,batch,budget,apc,0,0,MAX,MAX,profile,*flags])
    if variant=='differential':
        launch(dest,[SF,kvt,dest/'step',pages,1,1 if apc else 0,batch,budget,apc,0,0,MAX,MAX,profile,'--step'],'step')
        assert digest(next(dest.glob('result.*.csv')))==digest(next(dest.glob('step.*.csv')))


def run(tool, trace, dest, pages, batch, budget, apc):
    src=Path('inputs')/(trace+'.txt')
    files=[src,'code/native_tools.py','code/measure.py']
    if tool=='blis':
        files += [BLIS_SCENARIO,'blis-cli']
    elif tool=='aisim':
        from aisim import _runtime
        files += ['code/aisim_replay.py']
    else:
        files += [SF]
    metadata = dict(trace=trace, batch=batch,budget=budget,apc=apc,tool=tool, pages=pages if tool!='blis' else 'scenario')
    if tool=='aisim':
        metadata.update(aisim_runtime_sha256=digest(_runtime.__file__))
    freeze(dest,files,metadata)
    if tool=='blis':
        assert not apc
        blis(src,dest,batch,budget)
    elif tool=='aisim':
        launch(dest,['timeout','60','python3','-B','code/aisim_replay.py',src,dest,pages,batch,budget,apc])
    else:
        servefold(src,dest,pages,batch,budget,apc,tool)


if __name__=='__main__':
    run(sys.argv[1],sys.argv[2],Path(sys.argv[3]),*map(int,sys.argv[4:]))
