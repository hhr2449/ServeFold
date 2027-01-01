"""One real PR 61506 virtual engine. Keep delivery granular in every mode."""
from collections import Counter
from contextlib import ExitStack
from heapq import heapify,heappush,heappop
from importlib.metadata import version
from importlib.util import find_spec
from threading import Lock
import math
from pathlib import Path
import sys
import time

from .contract import (ROOT, COMMIT, CONFIG, MODES, check_price, config_for,
                       context_for, identify_source, in_range, validate)
from .plan import Planner
from .depth import blocked_at_depth
from .pricing import CLOCK, Linear, profile, provider_args


def depth_fallback(session):
    """One admission contract for the native depth planner and all four accelerators."""
    cfg = session.config
    p = cfg['page_size']
    if p not in (32, 64):
        return 'requires page_size=32 or 64'
    if not cfg['apc']:
        return 'requires prefix caching'
    if not cfg['full_isl']:
        return 'requires full_isl'

    from vllm.v1.core.kv_cache_coordinator import UnitaryKVCacheCoordinator
    from vllm.v1.core.single_type_kv_cache_manager import FullAttentionManager
    from vllm.v1.kv_cache_interface import FullAttentionSpec

    s = session.core.scheduler
    kv = s.kv_cache_manager
    groups = kv.coordinator.single_type_managers
    if not isinstance(kv.coordinator, UnitaryKVCacheCoordinator) or len(groups) != 1:
        return 'requires one whole-page prefix cache group'
    group = groups[0]
    spec = group.kv_cache_spec
    if (not isinstance(group, FullAttentionManager) or not isinstance(spec, FullAttentionSpec)
            or spec.sliding_window is not None or spec.attention_chunk_size is not None):
        return 'requires full attention without windowing or local chunks'
    # One prefix key, one physical block and one worker table entry per page.
    if not (p == s.block_size == s.hash_block_size == kv.block_pool.hash_block_size
            == group.block_size == spec.block_size
            and list(session.runner.block_tables.block_sizes) == [p]):
        return 'requires identical scheduler, prefix, cache and worker page sizes'
    if (group.max_admission_blocks_per_request is not None or kv.watermark_blocks
            or s.connector or s.log_stats or s.parallel_config.data_parallel_size != 1):
        return 'requires uncapped single-instance scheduling without watermark, connector or statistics'
    return None


class DepthPlanner(Planner):
    """Session.run checks depth_fallback before constructing this planner."""
    def __init__(self,s,mode):
        super().__init__(s,mode.removesuffix('_depth')+'_wait')

    def blocked(self):
        return blocked_at_depth(self.s)


# The upstream in-process drive clock and accelerator hooks are process-wide.
_SESSION = Lock()
VERSIONS = dict(vllm='0.31.0+cpu', torch='2.13.0+cpu', triton='3.8.0+cpu')


def _build(spec, cfg):
    if not __debug__:
        raise RuntimeError('PR invariant checks require Python without -O')
    pkg = find_spec('vllm')
    if pkg is None or not pkg.origin:
        raise ImportError('put the pinned vLLM PR source on PYTHONPATH before the CPU wheel')
    source = Path(pkg.origin).resolve().parents[1]
    commit, pins = identify_source(source)
    versions = {name: version(name) for name in VERSIONS}
    if versions != VERSIONS:
        raise NotImplementedError(f'expected CPU dependencies {VERSIONS}, found {versions}')
    import torch
    from vllm.engine.arg_utils import EngineArgs
    from vllm.platforms import current_platform
    from vllm.v1.worker.simulated import offline
    if not current_platform.is_cpu() or torch.version.cuda is not None:
        raise NotImplementedError('PR adapter requires CPU-only vLLM and Torch')
    timing = dict(simulate_forward=True, timing='linear' if commit == COMMIT else 'constant',
                  timing_args=provider_args(spec), clock='virtual')
    physical = cfg['pages'] + 1
    block = cfg['page_size']
    # Single layer, one KV head, head dimension 64, fp32 K and V.
    kv_bytes = physical * block * 2 * 64 * 4
    args = EngineArgs(model=str(ROOT/'model'), skip_tokenizer_init=True, enforce_eager=True,
        max_model_len=context_for(cfg), dtype='float32', seed=510,
        max_num_seqs=cfg['max_seqs'], max_num_batched_tokens=cfg['budget'],
        block_size=block, num_gpu_blocks_override=physical, kv_cache_memory_bytes=kv_bytes,
        scheduler_reserve_full_isl=cfg['full_isl'], watermark=0.0, enable_prefix_caching=cfg['apc'],
        scheduling_policy=cfg['policy'], long_prefill_token_threshold=cfg['long_prefill_token_threshold'],
        prefill_schedule_interval=cfg['prefill_schedule_interval'],
        long_prefill_token_threshold_adaptive=False,
        enable_chunked_prefill=True, async_scheduling=False, disable_log_stats=True, simulation_config=timing)
    return offline.make_engine(args), dict(source_checks=pins, source=str(source),
        versions=versions, commit=commit, timing=timing, python=sys.version,
        model='llama-8192', kv_cache_memory_bytes=kv_bytes)


class Session:
    """A serial in-process native engine. Each job starts with a cold cache."""
    def __init__(self, clock=None, config=None):
        start = time.perf_counter_ns()
        self._spec = profile(CLOCK if clock is None else clock)
        self.config = config_for(CONFIG if config is None else config)
        check_price(self._spec, self.config)
        self.closed = True
        self.completed = 0
        if not _SESSION.acquire(blocking=False):
            raise RuntimeError('only one native Session may be open per process')
        ready = False
        try:
            self.engine, self.runtime = _build(self._spec, self.config)
            self.closed = False
            self.core = self.engine.engine_core.engine_core
            self.runner = self.core.model_executor.driver_worker.worker.model_runner
            self._check_engine()
            self.runtime['init_ns'] = time.perf_counter_ns() - start
            ready = True
        finally:
            if not ready:
                if self.closed:
                    _SESSION.release()
                else:
                    self.close()

    def _check_engine(self):
        from vllm.v1.worker.simulated import offline
        from vllm.v1.worker.simulated.timing import VirtualClock
        if self.runtime['commit'] == COMMIT:
            from vllm.v1.worker.simulated.timing import LinearTimingProvider as Provider
        else:
            from vllm.v1.worker.simulated.timing import ConstantTimingProvider as Provider
        from vllm.v1.worker.simulated.model_runner import SimulatedModelRunner
        from vllm.v1.core.sched.scheduler import Scheduler
        from vllm.v1.core.sched.request_queue import FCFSRequestQueue, PriorityRequestQueue
        from vllm.v1.engine.core import EngineCore
        s = self.core.scheduler
        pool = s.kv_cache_manager.block_pool
        state = self.runner.req_states
        actual = dict(page_size=s.block_size, pages=pool.get_num_free_blocks(),
            max_seqs=s.max_num_running_reqs, budget=s.max_num_scheduled_tokens,
            apc=pool.enable_caching, full_isl=s.scheduler_reserve_full_isl,
            policy=s.policy.value, long_prefill_token_threshold=s.scheduler_config.long_prefill_token_threshold,
            prefill_schedule_interval=s.scheduler_config.prefill_schedule_interval)
        # In both snapshots only DP overrides the base core's no-throttle
        # method. The earlier scheduler has no local hold of its own.
        local_gate = hasattr(s, 'local_prefill_interval')
        local_interval = s.local_prefill_interval if local_gate else 1
        external_gate = type(self.core)._should_throttle_prefills is not EngineCore._should_throttle_prefills
        queue = PriorityRequestQueue if self.config['policy'] == 'priority' else FCFSRequestQueue
        provider = self.runner.timing_provider
        worker = self.core.model_executor.driver_worker.worker
        self.runtime.update(config=actual, physical_pages=len(pool.blocks), profile=self._spec.copy(),
            hash_block_size=s.hash_block_size, max_model_len=s.max_model_len,
            scheduler=type(s).__name__, policy=s.policy.value, worker=type(worker).__name__,
            waiting=type(s.waiting).__name__, kv_holding_waiting=type(s.kv_holding_waiting).__name__,
            long_prefill_token_threshold=actual['long_prefill_token_threshold'],
            local_prefill_interval=local_interval, local_prefill_gate=local_gate,
            external_prefill_gate=external_gate, data_parallel_size=s.parallel_config.data_parallel_size,
            adaptive=s.adaptive_long_prefill_threshold,
            runner=type(self.runner).__name__, active_slots=s.max_num_active_reqs,
            worker_slots=state.max_num_reqs, worker_budget=state.max_num_batched_tokens,
            worker_context=state.max_model_len, worker_blocks=list(self.runner.block_tables.block_sizes),
            provider=type(provider).__name__, clock=type(self.runner.clock).__name__)
        source = Path(self.runtime['source'])
        for filename in self.runtime['source_checks']:
            module = filename[:-3].replace('/', '.')
            if module in sys.modules and Path(sys.modules[module].__file__).resolve() != source/filename:
                raise RuntimeError(f'found mixed vLLM source trees at {module}')
        if (not isinstance(s, Scheduler) or not isinstance(self.runner, SimulatedModelRunner)
                or type(worker).__name__ != 'SimulatedWorker' or not s.use_v2_model_runner
                or not isinstance(provider, Provider)
                or any(getattr(provider, k) != v for k, v in provider_args(self._spec).items())
                or not isinstance(self.runner.clock, VirtualClock)
                or offline.engine_clock(self.engine) is not self.runner.clock
                or self.core.async_scheduling or len(self.runner._stage_free_at) != 1
                or actual != self.config or len(pool.blocks) != actual['pages'] + 1
                or not pool.null_block.is_null or s.max_num_active_reqs != actual['max_seqs']
                or not s.scheduler_config.enable_chunked_prefill or s.scheduler_config.watermark
                or not isinstance(s.waiting, queue) or not isinstance(s.kv_holding_waiting, queue)
                or external_gate or s.parallel_config.data_parallel_size != 1
                or local_gate != (self.runtime['commit'] == COMMIT)
                or (local_gate and local_interval != actual['prefill_schedule_interval'])
                or s.adaptive_long_prefill_threshold or s.max_model_len != context_for(actual)
                or s.hash_block_size != actual['page_size'] or pool.hash_block_size != s.hash_block_size
                or state.max_num_reqs != actual['max_seqs'] or state.max_model_len != s.max_model_len
                or state.max_num_batched_tokens != actual['budget']
                or self.runtime['worker_blocks'] != [actual['page_size']]):
            raise RuntimeError(f'native configuration drift: {self.runtime}')

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                self.engine.engine_core.shutdown()
            finally:
                _SESSION.release()

    def _drained(self):
        s = self.core.scheduler
        pool = s.kv_cache_manager.block_pool
        if (self.engine.has_unfinished_requests() or s.running or s.requests or s.waiting
                or s.deferred_waiting or s.kv_holding_waiting or s._inflight_prefills
                or self.runner._pending_step is not None
                or pool.get_num_free_blocks() != self.config['pages']):
            raise RuntimeError('native job did not release all requests and KV pages')
        if self.runner.req_states.req_id_to_index.keys() - s.finished_req_ids:
            raise RuntimeError('worker contains an owner not queued for retirement')

    def _cold_start(self):
        self._drained()
        s = self.core.scheduler
        pool = s.kv_cache_manager.block_pool
        if self.completed:
            if self.config['apc'] and not self.engine.reset_prefix_cache():
                raise RuntimeError('native prefix reset failed')
            # Reset only the drained single-stage virtual time origin. The next
            # real schedule carries finished_req_ids to retire old worker rows.
            self.runner.clock._now = 0.0
            self.runner._stage_free_at[0] = 0.0
            self.runner._last_output = None
            # Reset the same fields as Scheduler.__init__, only after drain.
            # Do not discard finished_req_ids or rewind physical schedule IDs.
            s.prefill_capacity_bound = False
            if self.runtime['local_prefill_gate']:
                s.num_executed_steps = 0
                s.last_prefill_step = -s.local_prefill_interval
        if len(pool.cached_block_hash_to_block) or pool.cached_block_hashes_by_block:
            raise RuntimeError('prefix entries survived the job boundary')

    def _cadence(self):
        s = self.core.scheduler
        state = dict(prefill_capacity_bound=s.prefill_capacity_bound)
        if self.runtime['local_prefill_gate']:
            state.update(num_executed_steps=s.num_executed_steps, last_prefill_step=s.last_prefill_step)
        return state

    def run(self, case, mode='native', audit=False):
        if self.closed:
            raise RuntimeError('session closed')
        if mode not in MODES or type(audit) is not bool:
            raise ValueError(f'expected one of {MODES} and boolean audit')
        start = time.perf_counter_ns()
        cpu = time.process_time_ns()
        graph = validate(case)
        if config_for(case['config']) != self.config or self.config != self.runtime['config'] or profile(case['clock']) != self._spec:
            raise ValueError('configuration or clock changed, open a matching Session')
        if mode != 'native':
            reason = depth_fallback(self)
            if reason:
                raise NotImplementedError(reason)
        ok = False
        try:
            self._cold_start()
            with ExitStack() as hooks:
                result = _execute(self, graph, mode, audit, hooks)
            self._drained()
            self.completed += 1
            result.update(ordinal=self.completed, wall_ns=time.perf_counter_ns()-start,
                          cpu_ns=time.process_time_ns()-cpu, cold_start=True)
            ok = True
            return result
        finally:
            if not ok:
                self.close()


def _execute(session,graph,mode,audit,hooks):
    from vllm.sampling_params import SamplingParams,RequestOutputKind
    from vllm.v1.worker.simulated import offline
    engine,core,runner=session.engine,session.core,session.runner
    s=core.scheduler
    clock=offline.engine_clock(engine)
    initial=s.current_step
    worker_start=runner._step_index
    modern=session.runtime['commit']==COMMIT
    if modern:
        executed_start=s.num_executed_steps
    planner=DepthPlanner(s,mode) if mode.endswith('_depth') else Planner(s,mode)
    price=Linear(session._spec) if session._spec!=CLOCK else None
    planner.price=price
    counts=Counter()
    pool=s.kv_cache_manager.block_pool
    allocations=Counter()
    rows=[None]*len(graph.rows)
    names={}
    queue_keys=[]
    spans=[]
    steps=[]
    victims=[]
    accepted={}
    withdrawals=[]
    if audit:
        cadence=dict(start=session._cadence(),after_preemption=[])
    completed={}
    pending=[(r['arrival_ns'],i) for i,r in enumerate(graph.rows) if not graph.parents[i]]
    heapify(pending)

    def restore(obj,key):
        if key in vars(obj):
            hooks.callback(setattr,obj,key,vars(obj)[key])
        else:
            hooks.callback(delattr,obj,key)

    def watch(obj,key,after=None):
        method=getattr(obj,key)
        def observed(*a,**kw):
            counts[key]+=1
            result=method(*a,**kw)
            if after:
                after(result)
            return result
        restore(obj,key)
        setattr(obj,key,observed)

    def allocation(blocks):
        counts['new_blocks']+=len(blocks)
        allocations[s.current_step-initial]+=len(blocks)

    def record(plan):
        grants=[]
        for rid,k in plan.num_scheduled_tokens.items():
            row=rows[names[rid]]
            if 'admit_ns' not in row:
                row['admit_ns']=now
            req=s.requests[rid]
            if len(row['admission_hits'])==req.num_preemptions:
                # schedule has advanced by k. Only a real grant counts, never
                # a failed lookup before a later turn of the waiting queue.
                row['admission_hits'].append([now,req.num_computed_tokens-k])
            row['computed_tokens']+=k
            if audit:
                grants.append([row['id'],k])
        # Preserve real preemption order. The scheduler result only stores a set.
        if set(victims) != (plan.preempted_req_ids or set()):
            raise RuntimeError('scheduler preemption trace disagrees with its output')
        number=len(steps)+1
        if victims and session.config['prefill_schedule_interval']>1:
            cadence['after_preemption'].append(dict(step=number,**session._cadence()))
        for rid in victims:
            row=rows[names[rid]]
            row['preemptions']+=1
            if rid in accepted:
                k,blocks=accepted[rid]
                if rid in plan.num_scheduled_tokens:
                    raise RuntimeError('preempted allocation remained in the grant list')
                withdrawals.append(dict(step=number,id=row['id'],tokens=k,new_blocks=blocks))
        accepted.clear()
        steps.append(dict(step=number,start_ns=now,grants=grants,
                          new_blocks=allocations.pop(number,0),free_after_alloc=pool.get_num_free_blocks(),
                          victims=[rows[names[rid]]['id'] for rid in victims]))

    def span(item):
        accepted.clear()
        item['start']-=initial
        item['members']=[names[rid] for rid in item['members']]
        if audit:
            for j in item['members']:
                rows[j]['computed_tokens']+=item['length']
        item['members']=[rows[j]['id'] for j in item['members']]
        item['waiting']=len(s.waiting)
        if price:
            item.update(first_cost_ns=price.next_ns,slope_ns=price.delta,start_kv=price.kv)
        spans.append(item)
        if audit:
            assert item['start']==len(steps)+1
            # A span has no admission, release or touch. Its allocator events
            # were observed at their logical steps before the first delivery.
            free=pool.get_num_free_blocks()+item['pages']
            for _ in range(item['length']):
                number=len(steps)+1
                new=allocations.pop(number,0)
                free-=new
                steps.append(dict(step=number,grants=[[k,1] for k in item['members']],victims=[],
                                  new_blocks=new,free_after_alloc=free,free_after_finish=free))
            if free!=pool.get_num_free_blocks():
                raise RuntimeError('span allocation events disagree with page count')

    # A priority victim may be the current owner, leaving a real scheduler
    # step with worker cleanup but no timed execution, even with audit off.
    preempt=s._preempt_request
    def observe_preemption(request,*a,**kw):
        result=preempt(request,*a,**kw)
        victims.append(request.request_id)
        return result
    restore(s,'_preempt_request')
    s._preempt_request=observe_preemption
    if audit:
        if session.config['policy']=='priority':
            manager=s.kv_cache_manager
            allocate=manager.allocate_slots
            def observe_allocation(request,num_new_tokens,*a,**kw):
                before=counts['new_blocks']
                result=allocate(request,num_new_tokens,*a,**kw)
                if result is not None:
                    accepted[request.request_id]=(num_new_tokens,counts['new_blocks']-before)
                return result
            restore(manager,'allocate_slots')
            manager.allocate_slots=observe_allocation
        counts['new_blocks']=0
        watch(s.kv_cache_manager.block_pool,'get_new_blocks',allocation)
        watch(s.kv_cache_manager,'get_computed_blocks')
        watch(s,'schedule',record)
        watch(s,'update_from_output')
        worker_hook='_update_request_states' if modern else 'update_requests'
        watch(runner,worker_hook)
        watch(runner,'postprocess_sampled')
        watch(runner.timing_provider,'estimate')
        watch(engine.output_processor,'process_outputs')
    if price:
        price.observe(runner.timing_provider,hooks)
    if mode!='native':
        from .span import install
        if not audit:
            restore(s,'schedule')
        restore(core,'step_fn')
        install(core,runner,span,planner)

    clock.horizon=math.inf
    now=logical=empty=retired=0
    while pending or engine.has_unfinished_requests():
        while pending and pending[0][0]<=now:
            release,i=heappop(pending)
            req=graph.rows[i]
            params=SamplingParams(temperature=0.,ignore_eos=True,detokenize=False,
                max_tokens=len(req['output_ids']),output_kind=RequestOutputKind.DELTA,
                trace_decode_token_ids=req['output_ids'])
            # offline.add_token_request renders this same input but omits
            # both priority and arrival_time, leaving a wall-clock tie break.
            (prompt,)=engine.renderer.render_cmpl([{'prompt_token_ids':req['prompt_ids']}])
            rank=float(len(queue_keys)+1)
            priority=req.get('priority',0)
            rid=engine.add_request(str(i),prompt,params,arrival_time=rank,priority=priority)
            actual=s.requests[rid]
            if (actual.priority,actual.arrival_time)!=(priority,rank):
                raise RuntimeError(f'native queue key drift at request {i}')
            queue_keys.append([req['id'],actual.priority,actual.arrival_time])
            names[rid]=i
            rows[i]=dict(id=req['id'],arrival_ns=release,submitted_ns=now,output_ids=[],token_ns=[],
                         **(dict(computed_tokens=0,preemptions=0,admission_hits=[]) if audit else {}))
        if not engine.has_unfinished_requests():
            gap=pending[0][0]-now
            clock.horizon=math.inf
            tick=clock.now()
            in_range(now + gap)
            clock.sleep_until(tick+gap/1e9)
            if round((clock.now()-tick)*1e9)!=gap:
                raise RuntimeError('PR idle duration lost ns precision')
            now+=gap
            continue
        planner.until=pending[0][0]-now if pending else None
        tick=clock.now()
        if price:
            price.duration=0
        clock.horizon=tick+planner.until/1e9 if pending else math.inf
        chunks=engine.step()
        duration=price.duration if price else CLOCK["step_ns"]
        # The worker counts only nonempty grants. A bounded decode span
        # advances this counter up front and delivers one round at a time.
        executed_round=runner._step_index-worker_start > logical-empty
        if not executed_round and not victims:
            raise RuntimeError(f'stalled PR at step {logical+1}: no grant or preemption')
        if audit and executed_round != bool(steps[logical]['grants']):
            raise RuntimeError('worker execution disagrees with the grant list')
        if victims:
            if any(rid in runner.req_states.req_id_to_index for rid in victims):
                raise RuntimeError('preempted worker row survived the scheduler step')
            retired+=len(victims)
            victims.clear()
            if not executed_round:
                if chunks or (price and price.duration):
                    raise RuntimeError('zero-time preemption carried a model execution')
                duration=0
                empty+=1
        # Only the integer delivery clock defines the supported endpoint.
        # Repeated float-second sleeps can drift by multiple ns in either direction.
        in_range(now + duration)
        elapsed=round((clock.now()-tick)*1e9)
        if elapsed!=duration or (not duration and executed_round):
            raise RuntimeError(f'PR clock at {now} ns advanced {elapsed} ns, expected {duration}')
        if audit:
            entry=steps[logical]
            entry.update(start_ns=now,end_ns=now+duration)
            if 'free_after_finish' not in entry:
                entry['free_after_finish']=pool.get_num_free_blocks()
            if session._spec['kind']=='linear':
                entry['price_shape']=list(price.shape) if duration else [0,0,0]
        logical+=1
        now+=duration
        for chunk in chunks:
            i=int(chunk.request_id)
            row=rows[i]
            ids=chunk.outputs[0].token_ids
            row['output_ids'].extend(ids)
            row['token_ns'].extend([now]*len(ids))
            if chunk.finished:
                row.update(first_ns=row['token_ns'][0],finish_ns=now,hit_tokens=chunk.num_cached_tokens)
                completed[i]=now
                for j in graph.children[i]:
                    graph.remaining[j]-=1
                    if not graph.remaining[j]:
                        heappush(pending,(in_range(graph.bound(j,completed)),j))
    clock.horizon=math.inf
    covered=sum(v['length'] for v in spans)
    assert logical==s.current_step-initial
    executed=runner._step_index-worker_start
    assert executed==logical-empty
    if modern:
        assert s.num_executed_steps-executed_start==executed
    if audit:
        cadence['end']=session._cadence()
        assert len(steps)==logical==counts['process_outputs']==counts['schedule']+covered
        assert counts['estimate']+empty==counts['schedule']==counts['update_from_output']==counts[worker_hook]
        assert not allocations and sum(t['new_blocks'] for t in steps)==counts['new_blocks']
    for i,r in enumerate(rows):
        if audit:
            hits=r['admission_hits']
            if len(hits)!=r['preemptions']+1 or hits[0][0]!=r['admit_ns'] or any(n<0 for _,n in hits):
                raise RuntimeError(f'incomplete admission accounting at request {i}')
            r['cumulative_hit_tokens']=sum(n for _,n in hits)
        if r['output_ids']!=graph.rows[i]['output_ids'] or r['arrival_ns']!=graph.bound(i,completed):
            raise RuntimeError(f'PR replay changed output or release for request {i}')
    return dict(backend='pr:'+mode,version=session.runtime['commit'],clock_rule="virtual-"+session._spec["kind"],
                effective_config=session.runtime['config'].copy(),queue_keys=queue_keys,fallback=None,
                local_prefill_interval=session.runtime['local_prefill_interval'],
                profile=session._spec.copy(),rows=rows,
                audit=audit,counters=dict(logical_steps=logical,schedule_calls=logical-covered,covered_steps=covered,
                              schedule_source='observed' if audit else 'logical_minus_covered',
                              macro_steps=len(spans),empty_steps=empty,executed_steps=executed,
                              retired_victims=retired,**counts),spans=spans,reasons=dict(planner.reasons),
                **(dict(steps=steps,withdrawals=withdrawals,cadence=cadence) if audit else {}))
