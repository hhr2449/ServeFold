"""TP1 only. One logical device per process, selected and verified by physical UUID."""
import hashlib, json, os, sys, subprocess, time
from pathlib import Path
from time import perf_counter_ns as now
from cases20 import warm, train, hold, tokens, capacity_grid

def label(uuid):
    return hashlib.sha256(uuid.encode()).hexdigest()[:12]

def resolve(alias):
    devices=subprocess.check_output(['nvidia-smi','--query-gpu=uuid','--format=csv,noheader'],text=True).split()
    uuid,=[u for u in devices if label(u)==alias]
    import pynvml as nv
    nv.nvmlInit()
    h=nv.nvmlDeviceGetHandleByUUID(uuid)
    if nv.nvmlDeviceGetComputeRunningProcesses(h):
        raise RuntimeError(f"{alias} has compute jobs, refusing to start")
    os.environ['CUDA_VISIBLE_DEVICES']=uuid
    return uuid,h,nv

def save(path,obj):
    with Path(path).open('x') as f: json.dump(obj,f,separators=(',',':'))

class Worker:
    def __init__(self,alias):
        t=now()
        uuid,self.h,self.nv=resolve(alias)
        os.environ['VLLM_ENABLE_V1_MULTIPROCESSING']='0'
        import torch, vllm
        self.torch=torch
        self.Sampling=vllm.SamplingParams
        self.alias=alias
        assert torch.cuda.device_count()==1
        logical=str(torch.cuda.get_device_properties(0).uuid).lower().removeprefix('gpu-')
        assert logical==uuid.lower().removeprefix('gpu-'), 'CUDA mapping mismatch'
        args=dict(model=os.environ['SF20_MODEL'],dtype='bfloat16',
            skip_tokenizer_init=True,enforce_eager=True,max_model_len=2048,
            max_num_seqs=12,max_num_batched_tokens=384,enable_chunked_prefill=True,
            enable_prefix_caching=True,block_size=16,num_gpu_blocks_override=289,
            async_scheduling=False,scheduler_reserve_full_isl=True,watermark=0.0,
            disable_log_stats=True,seed=510,tensor_parallel_size=1,pipeline_parallel_size=1)
        self.llm=vllm.LLM(**args)
        self.engine=self.llm.llm_engine
        core=self.engine.engine_core.engine_core
        sched=core.scheduler
        self.manager=sched.kv_cache_manager
        self.pool=self.manager.block_pool
        self.free=self.pool.get_num_free_blocks
        assert self.free()==288 and sched.scheduler_reserve_full_isl
        assert not sched.scheduler_config.async_scheduling and sched.scheduler_config.watermark==0
        self.meta=dict(cfg=args,torch=torch.__version__,vllm=vllm.__version__,alias=alias,
                       pid=os.getpid(),device_count=torch.cuda.device_count(),uuid_match=True,
                       physical=len(self.pool.blocks),usable=self.free(),init_ns=now()-t,
                       start=t,ready=now(),status=self.status(),python=sys.version,
                       scheduler=str(sched.scheduler_config),cpu=sorted(os.sched_getaffinity(0)),
                       source={f:hashlib.sha256(Path(f).read_bytes()).hexdigest() for f in ['worker20.py','cases20.py']})
        schedule=sched.schedule
        def capture(*args,**kwargs):
            b=now()
            x=schedule(*args,**kwargs)
            mid=now()
            batch=[]
            for rid,k in x.num_scheduled_tokens.items():
                req=sched.requests[rid]
                i=self.ids[rid]
                batch.append([i,k,req.num_computed_tokens-k,req.num_output_tokens])
                key=self.rows[i][3]
                if self.telemetry and key>=0 and key not in self.keys:
                    self.keys[key]=list(req.block_hashes[:8])
                    assert len(self.keys[key])==8
            self.frame.update(schedule_ns=mid-b,launch_free=self.free(),batch=batch,
                              preempt=sorted(self.ids[r] for r in x.preempted_req_ids or ()))
            self.frame['read_ns']=now()-mid
            return x
        sched.schedule=capture
    def status(self):
        h,nv=self.h,self.nv
        return dict(used=nv.nvmlDeviceGetMemoryInfo(h).used,sm=nv.nvmlDeviceGetClockInfo(h,nv.NVML_CLOCK_SM),
                    watts_mw=nv.nvmlDeviceGetPowerUsage(h),temp=nv.nvmlDeviceGetTemperature(h,nv.NVML_TEMPERATURE_GPU),
                    compute_pids=[p.pid for p in nv.nvmlDeviceGetComputeRunningProcesses(h)])
    def begin(self,name,cap,rows,telemetry=False):
        assert not self.engine.has_unfinished_requests()
        assert self.manager.reset_prefix_cache()
        self.reserve=self.pool.get_new_blocks(288-cap)
        assert self.free()==cap
        self.rows=rows
        self.telemetry=telemetry
        self.ids={}
        self.keys={}
        self.records={}
        self.frames=[]
        self.name=name
        self.cap=cap
        self.msgs=[(str(i),dict(prompt_token_ids=tokens(i,p,key)),
                    self.Sampling(ignore_eos=True,max_tokens=n,temperature=0.0,detokenize=False))
                   for i,(_,p,n,key) in enumerate(rows)]
        self.torch.cuda.synchronize()
        self.before=self.status()
    def snapshot(self):
        result={}
        for key,hashes in self.keys.items():
            count=0
            for bh in hashes:
                if self.pool.get_cached_block(bh,[0]) is None:break
                count+=1
            result[key]=count
        return result
    def add(self,i):
        assert i not in self.records
        t=now()
        rid=self.engine.add_request(*self.msgs[i])
        self.ids[rid]=i
        self.records[i]=dict(enqueue_start=t,enqueue=now(),response=[],round=len(self.frames))
    def step(self):
        self.frame=dict(free=self.free(),submitted=len(self.ids))
        a=now()
        outputs=self.engine.step()
        z=now()
        self.frame.update(start=a,end=z,final_free=self.free())
        self.frames.append(self.frame)
        done=[]
        for o in outputs:
            i=int(o.request_id)
            r=self.records[i]['response']
            if len(o.outputs[0].token_ids)>len(r):
                r.append(z)
                assert len(r)==len(o.outputs[0].token_ids)
            if o.finished:done.append(i)
        return done
    def finish(self,base):
        self.torch.cuda.synchronize()
        assert self.free()==self.cap and not self.engine.has_unfinished_requests()
        assert all(len(r['response'])==self.rows[i][2] for i,r in self.records.items())
        if self.reserve:self.pool.free_blocks(self.reserve)
        assert self.free()==288
        return dict(name=self.name,alias=self.alias,pages=self.cap,base=base,rows=self.rows,
                    frames=self.frames,records=self.records,before=self.before,after=self.status(),
                    peak_alloc=self.torch.cuda.max_memory_allocated())
    def single(self,name,cap,rows):
        self.begin(name,cap,rows)
        i=0
        base=now()
        while i<len(rows) or self.engine.has_unfinished_requests():
            if not self.engine.has_unfinished_requests():
                wait=base+rows[i][0]-now()
                if wait>0:time.sleep(wait*1e-9)
            while i<len(rows) and rows[i][0]<=now()-base:
                self.add(i)
                i+=1
            if self.engine.has_unfinished_requests():self.step()
        return self.finish(base)

def kv_layout(folder):
    path=Path(folder)/'config.json'
    cfg=json.loads(path.read_text())
    if cfg['model_type']!='qwen3' or cfg.get('sliding_window') is not None:
        raise ValueError('requires dense Qwen3 full attention')
    page=2*cfg['num_hidden_layers']*cfg['num_key_value_heads']*cfg['head_dim']*2*16
    return dict(config=hashlib.sha256(path.read_bytes()).hexdigest(),page_bytes=page,
                dtype='bf16',reserved=1,block_size=16)

def single(alias,phase,path):
    w=Worker(alias)
    w.meta['kv_layout']=kv_layout(w.meta['cfg']['model'])
    save(path/'meta.json',w.meta)
    for case in warm():save(path/(case[0]+'.json'),w.single(*case))
    phases={'train':train,'test':lambda:hold(7),'independent':lambda:[*hold(7),*hold(19)],
            'budget':lambda:hold(7,capacity_grid(w.meta['kv_layout']))}
    for case in phases[phase]():
        data=w.single(*case)
        save(path/(case[0]+'.json'),data)
        print(case[0],len(data['frames']),data['frames'][-1]['end']-data['base'],flush=True)
    save(path/'done.json',dict(end=now(),status=w.status()))

if __name__=='__main__':
    single(sys.argv[1],sys.argv[2],Path(sys.argv[3]))
