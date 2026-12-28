"""G4. One vLLM scheduler, two TP ranks. Frontend has no CUDA context."""
import hashlib, os, sys, time
from pathlib import Path
from time import perf_counter_ns as now
from worker20 import Worker, resolve, save
from cases20 import train, hold, warm, tokens

def rank_observe(worker,install):
    import hashlib, os, time, torch
    from vllm.distributed.parallel_state import get_tp_group
    tp=get_tp_group()
    i=torch.cuda.current_device()
    torch.cuda.synchronize(i)
    uid=str(torch.cuda.get_device_properties(i).uuid).lower().removeprefix('gpu-')
    runner=worker.model_runner
    if install:
        original=runner._model_forward
        runner.sf20_forward=[]
        def wrapped(*args,**kwargs):
            t=time.perf_counter_ns()
            x=original(*args,**kwargs)
            runner.sf20_forward.append((t,time.perf_counter_ns()))
            return x
        runner._model_forward=wrapped
    records=runner.sf20_forward
    runner.sf20_forward=[]
    return dict(rank=tp.rank_in_group,size=tp.world_size,pid=os.getpid(),
                backend=str(torch.distributed.get_backend(tp.device_group)),
                alias=hashlib.sha256(('GPU-'+uid).encode()).hexdigest()[:12],
                logical=i,used=torch.cuda.memory_allocated(),peak=torch.cuda.max_memory_allocated(),
                free=torch.cuda.mem_get_info()[0],host_forward=records)

class TP:
    add=Worker.add
    step=Worker.step
    single=Worker.single
    def inspect(self,install=False):
        ranks=self.llm.collective_rpc(rank_observe,args=(install,),timeout=90)
        assert sorted(r['rank'] for r in ranks)==[0,1]
        assert {r['alias'] for r in ranks}==set(self.aliases)
        assert all(r['size']==2 for r in ranks)
        return ranks
    def __init__(self,aliases):
        t=now()
        self.aliases=aliases
        uuids=[resolve(a)[0] for a in aliases]
        assert len(set(uuids))==2
        os.environ.update(CUDA_VISIBLE_DEVICES=','.join(uuids),VLLM_ENABLE_V1_MULTIPROCESSING='0',
                          VLLM_WORKER_MULTIPROC_METHOD='spawn')
        import vllm,torch
        self.Sampling=vllm.SamplingParams
        args=dict(model=os.environ['SF20_MODEL'],dtype='bfloat16',
            skip_tokenizer_init=True,enforce_eager=True,max_model_len=2048,
            max_num_seqs=12,max_num_batched_tokens=384,enable_chunked_prefill=True,
            enable_prefix_caching=True,block_size=16,num_gpu_blocks_override=289,
            async_scheduling=False,scheduler_reserve_full_isl=True,watermark=0.0,
            disable_log_stats=True,seed=510,tensor_parallel_size=2,pipeline_parallel_size=1,
            distributed_executor_backend='mp')
        self.llm=vllm.LLM(**args)
        self.engine=self.llm.llm_engine
        sched=self.engine.engine_core.engine_core.scheduler
        self.manager=sched.kv_cache_manager
        self.pool=self.manager.block_pool
        self.free=self.pool.get_num_free_blocks
        assert self.free()==288 and sched.scheduler_reserve_full_isl and not sched.scheduler_config.async_scheduling
        self.meta=dict(cfg=args,torch=torch.__version__,vllm=vllm.__version__,ranks=self.inspect(True),
                       start=t,physical=len(self.pool.blocks),usable=self.free(),init_ns=now()-t,ready=now(),
                       source={f:hashlib.sha256(Path(f).read_bytes()).hexdigest() for f in ['cases20.py','tp20.py','worker20.py']})
        schedule=sched.schedule
        def capture(*args,**kwargs):
            t=now()
            x=schedule(*args,**kwargs)
            s=now()
            batch=[[self.ids[i],k,sched.requests[i].num_computed_tokens-k,sched.requests[i].num_output_tokens]
                   for i,k in x.num_scheduled_tokens.items()]
            self.frame.update(schedule_ns=s-t,launch_free=self.free(),batch=batch,
                              preempt=sorted(self.ids[r] for r in x.preempted_req_ids or ()))
            return x
        sched.schedule=capture
    def begin(self,name,cap,rows):
        assert not self.engine.has_unfinished_requests() and self.manager.reset_prefix_cache()
        self.reserve=self.pool.get_new_blocks(288-cap)
        assert self.free()==cap
        self.rows=rows
        self.ids={};self.records={};self.frames=[]
        self.name=name;self.cap=cap
        self.msgs=[(str(i),dict(prompt_token_ids=tokens(i,p,key)),self.Sampling(ignore_eos=True,
                    max_tokens=n,temperature=0.0,detokenize=False)) for i,(_,p,n,key) in enumerate(rows)]
    def finish(self,base):
        assert self.free()==self.cap and not self.engine.has_unfinished_requests()
        assert len(self.records)==len(self.rows)
        assert all(len(r['response'])==self.rows[i][2] for i,r in self.records.items())
        if self.reserve:self.pool.free_blocks(self.reserve)
        assert self.free()==288
        ranks=self.inspect()
        assert all(len(r['host_forward'])==len(self.frames) for r in ranks)
        return dict(name=self.name,pages=self.cap,base=base,rows=self.rows,
                    frames=self.frames,records=self.records,ranks=ranks)

def main(aliases,phase,path):
    w=TP(aliases)
    save(path/'meta.json',w.meta)
    for case in warm():
        data=w.single(*case)
        save(path/(case[0]+'.json'),data)
        print(case[0],'rank steps',[len(r['host_forward']) for r in data['ranks']],flush=True)
    for case in (train() if phase=='tp2' else hold(7)):
        data=w.single(*case)
        save(path/(case[0]+'.json'),data)
        print(case[0],len(data['frames']),data['frames'][-1]['end']-data['base'],flush=True)
    save(path/'done.json',dict(end=now()))

if __name__=='__main__':main(sys.argv[1:3],sys.argv[3],Path(sys.argv[4]))
