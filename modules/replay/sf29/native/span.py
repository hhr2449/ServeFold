"""Phase ordered advancement of closed synchronous decode intervals."""
from collections import deque
import math

import torch
from vllm.v1.engine import EngineCoreOutput, EngineCoreOutputs
from vllm.v1.worker.simulated.timing import VirtualClock


def install(core, runner, report, plan_interval=None):
    s = core.scheduler
    manager = s.kv_cache_manager
    clock = runner.clock
    p = s.block_size
    assert isinstance(clock, VirtualClock) and len(runner._stage_free_at) == 1
    assert not core.async_scheduling and not s.defer_block_free
    assert not runner.num_speculative_steps and runner._kv_transfers is None
    assert not runner.step_log and s.use_v2_model_runner
    assert len(manager.coordinator.single_type_managers) == 1
    native, schedule = core.step_fn, s.schedule
    tracks_execution = hasattr(s, 'num_executed_steps')  # absent on e14cdc39
    price = plan_interval.price if plan_interval is not None else None
    delta = {}
    replay = deque()

    def splice(*a, **kw):
        plan = schedule(*a, **kw)
        if delta:
            cached = plan.scheduled_cached_reqs
            assert cached.req_ids == list(delta)
            assert all(plan.num_scheduled_tokens[rid] == 1 for rid in delta)
            for i, rid in enumerate(cached.req_ids):
                ids = cached.new_block_ids[i]
                extra = delta[rid]
                if extra:
                    cached.new_block_ids[i] = (extra + (ids[0] if ids else []),)
            delta.clear()
        return plan

    @torch.inference_mode()
    def advance(n):
        assert not s.finished_req_ids and not delta
        assert len(s.running) <= s.max_num_scheduled_tokens
        assert runner._pending_step is None
        if plan_interval is None:
            assert math.isinf(clock.horizon) and not s.waiting
        states = runner.req_states
        trace = runner.sampler.trace_replay_state
        rounds = []
        for r in s.running:
            c = r.num_computed_tokens
            assert r.num_tokens == c+1 and not r.num_in_flight_tokens
            assert r.num_output_tokens and not r.num_preemptions and not r.is_prefill_chunk
            if plan_interval is None:
                assert r.max_tokens - r.num_output_tokens == n+1
            else:
                assert r.max_tokens - r.num_output_tokens >= n+1
            rid = r.request_id
            idx = states.req_id_to_index[rid]
            assert int(trace.trace_len.np[idx]) == r.max_tokens
            start = r.num_output_tokens
            outputs = trace.trace_token_ids.gpu[idx,start:start+n].to(torch.int64)
            rounds.append((r, idx, c, outputs))
        if price is not None:
            price.begin(len(rounds),sum(c for _,_,c,_ in rounds))
        need = sum((c+n+p-1)//p - (c+p-1)//p for _,_,c,_ in rounds)
        assert need <= manager.block_pool.get_num_free_blocks()
        # Before grant t the request has c+t computed positions and the next
        # sampled input. Materialize all known hashes without publishing them.
        order = []
        columns = []
        for j,(r,idx,c,outputs) in enumerate(rounds):
            ids = outputs.tolist()
            r.append_output_token_ids(ids[:-1])
            columns.append(ids)
            delta[r.request_id] = []
            order.extend([((-c)%p,j), ((-c-1)%p,j)])
        order.sort()  # simultaneous grow and publish keep running order
        events = 0
        first = s.current_step
        for base in range(0,n,p):
            for off,j in order:
                t = base + off
                if t >= n:
                    break
                r,_,c,_ = rounds[j]
                r.num_computed_tokens = c+t
                s.current_step = first+t+1
                new, = manager.allocate_slots(r,1).get_block_ids()
                delta[r.request_id].extend(new)
                events += 1
        assert sum(map(len, delta.values())) == need
        # One post_update per live owner, using the warmed single-row signature.
        def i32(*v):
            return torch.tensor(v,dtype=torch.int32)
        for j,(r,idx,c,outputs) in enumerate(rounds):
            r.num_computed_tokens = c+n
            r.append_output_token_ids(columns[j][-1])
            runner.postprocess_sampled(torch.tensor([idx]), outputs[:,None].T,
                                       i32(n),i32(0),i32(0,n))
        s.current_step = first+n
        if tracks_execution:
            s.num_executed_steps += n
        # No admission, preemption, queue change or prefill inside this
        # interval. A release step records the unserved queue. A span of
        # exclusively held steps preserves the previous capacity flag.
        if (not tracks_execution or s.prefill_capacity_bound or
                s.num_executed_steps - s.last_prefill_step >= s.local_prefill_interval):
            s.prefill_capacity_bound = bool(s.waiting)
        runner._step_index += n
        replay.extend(zip(*columns))
        report(dict(start=first+1, length=n, members=list(delta), pages=need,
                    events=events, postprocess=len(rounds)))

    def step():
        if not replay and not delta and s.running:
            if plan_interval is None:
                req = s.running[0]
                n = req.max_tokens - req.num_output_tokens - 1 if req.num_output_tokens else 0
            else:
                n = plan_interval()
            if n >= 2:
                advance(n)
        if not replay:
            return native()
        seconds = price.replay_s() if price is not None else 0.005
        clock.sleep_until(runner._run_pipeline(clock.now(),seconds))
        outputs = [EngineCoreOutput(request_id=k, new_token_ids=[x])
                   for k,x in zip(delta,replay.popleft(),strict=True)]
        return {0:EngineCoreOutputs(outputs=outputs)}, False

    s.schedule = splice
    core.step_fn = step
