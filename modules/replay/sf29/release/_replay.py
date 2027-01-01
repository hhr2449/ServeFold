"""Drive the wheel's synchronous frontend. The integer clock is external to vLLM."""
from contextlib import ExitStack
from heapq import heapify, heappop, heappush
from time import perf_counter_ns, process_time_ns

from ..native.contract import in_range
from ..native.pricing import Clock


class Driver:
    def __init__(self, scheduler, graph, spec, audit):
        self.s = scheduler
        self.graph = graph
        self.fee = Clock(spec)
        self.record_shape = spec["kind"] == "linear"
        self.audit = audit
        self.index = {}
        self.rows = [None] * len(graph.rows)
        self.steps = []
        self.events = []
        self.victims = []
        self.now = self.calls = 0
        self.pool = scheduler.kv_cache_manager.block_pool
        self.allocated = self.lookups = self.rejections = 0

    def observe(self, hooks):
        """Read actual allocations and victim order. Never change a scheduling decision."""
        m = self.s.kv_cache_manager
        pool = self.pool
        alloc = pool.get_new_blocks
        lookup = m.get_computed_blocks
        reserve = m.allocate_slots
        preempt = self.s._preempt_request

        def blocks(*args, **kw):
            answer = alloc(*args, **kw)
            self.allocated += len(answer)
            return answer

        def computed(*args, **kw):
            self.lookups += 1
            return lookup(*args, **kw)

        def slots(request, *args, **kw):
            free = pool.get_num_free_blocks()
            answer = reserve(request, *args, **kw)
            if answer is None:
                self.rejections += 1
                self.events.append(dict(kind="allocation_denied", step=self.calls+1,
                    id=self.rows[self.index[request.request_id]]["id"], free_before=free,
                    computed=request.num_computed_tokens, requested=request.num_tokens,
                    full_isl=kw.get("full_sequence_must_fit", False)))
            return answer

        def victim(request, *args, **kw):
            event = dict(kind="preempt", step=self.calls+1,
                         id=self.rows[self.index[request.request_id]]["id"],
                         free_before=pool.get_num_free_blocks(), computed=request.num_computed_tokens,
                         emitted=request.num_output_tokens)
            result = preempt(request, *args, **kw)
            event["free_after"] = pool.get_num_free_blocks()
            self.events.append(event)
            self.victims.append(request.request_id)
            return result

        for obj, name, callback in ((pool, "get_new_blocks", blocks),
                                    (m, "get_computed_blocks", computed),
                                    (m, "allocate_slots", slots),
                                    (self.s, "_preempt_request", victim)):
            hooks.callback(setattr, obj, name, getattr(obj, name))
            setattr(obj, name, callback)

    def sample(self, plan):
        grants = plan.num_scheduled_tokens
        if not grants:
            raise RuntimeError("no progress in release scheduler")
        self.calls += 1
        result, order = [], []
        pre = dec = kv = 0
        for rid, count in grants.items():
            i = self.index[rid]
            req = self.s.requests[rid]
            # Synchronous scheduler has already advanced by this grant.
            before = req.num_computed_tokens-count
            if before < req.num_prompt_tokens:
                pre += count
            else:
                dec += 1
                kv += before+count
            if self.audit:
                row = self.rows[i]
                if len(row["admission_hits"]) == req.num_preemptions:
                    row.setdefault("admit_ns", self.now)
                    row["admission_hits"].append([self.now, before])
                row["computed_tokens"] += count
                order.append([row["id"], count])
            script = self.graph.rows[i]["output_ids"]
            result.append([] if req.is_prefill_chunk else [script[req.num_output_tokens]])
        end = in_range(self.now+self.fee.device_ns(pre, dec, kv))
        if self.audit:
            if set(self.victims) != (plan.preempted_req_ids or set()):
                raise RuntimeError("release victim calls disagree with the scheduler result")
            for rid in self.victims:
                self.rows[self.index[rid]]["preemptions"] += 1
            step = dict(step=self.calls, start_ns=self.now, end_ns=end, grants=order,
                        victims=[self.rows[self.index[rid]]["id"] for rid in self.victims],
                        new_blocks=self.allocated-self.before_alloc,
                        free_after_alloc=self.pool.get_num_free_blocks())
            self.victims.clear()
            if self.record_shape:
                step["price_shape"] = [pre, dec, kv]
            self.steps.append(step)
        self.now = end
        return result

    def drive(self, llm):
        from vllm.sampling_params import SamplingParams, RequestOutputKind
        graph = self.graph
        pending = [(row["arrival_ns"], i) for i, row in enumerate(graph.rows) if not graph.parents[i]]
        heapify(pending)
        completed = {}
        last_delivery = 0
        initial = self.s.current_step
        while pending or llm.has_unfinished_requests():
            if not llm.has_unfinished_requests():
                self.now = max(self.now, pending[0][0])
            while pending and pending[0][0] <= self.now:
                at, i = heappop(pending)
                source = graph.rows[i]
                params = SamplingParams(max_tokens=len(source["output_ids"]), temperature=0.,
                                        ignore_eos=True, detokenize=False,
                                        output_kind=RequestOutputKind.DELTA)
                rid = llm.add_request(str(i), {"prompt_token_ids": source["prompt_ids"]},
                                      params, arrival_time=at/1e9)
                self.index[rid] = i
                row = self.rows[i] = dict(id=source["id"], arrival_ns=at, submitted_ns=self.now,
                                          output_ids=[], token_ns=[])
                if self.audit:
                    row.update(admission_hits=[], preemptions=0, computed_tokens=0)
            prev = self.calls
            self.before_alloc = self.allocated
            chunks = llm.step()
            if self.calls != prev+1 or self.s.current_step != initial+self.calls:
                raise RuntimeError("release frontend, scheduler and executor step counts differ")
            if self.audit:
                self.steps[-1]["free_after_finish"] = self.pool.get_num_free_blocks()
            for chunk in chunks:
                i = int(chunk.request_id)
                row = self.rows[i]
                ids = chunk.outputs[0].token_ids
                if ids:
                    last_delivery = self.calls
                row["output_ids"].extend(ids)
                row["token_ns"].extend([self.now]*len(ids))
                if chunk.finished:
                    row.update(first_ns=row["token_ns"][0], finish_ns=self.now,
                               hit_tokens=chunk.num_cached_tokens)
                    completed[i] = self.now
                    for child in graph.children[i]:
                        graph.remaining[child] -= 1
                        if not graph.remaining[child]:
                            heappush(pending, (in_range(graph.bound(child, completed)), child))
            if self.calls-last_delivery > 65536:
                raise RuntimeError("stalled release scheduler")
        for i, row in enumerate(self.rows):
            if (row["output_ids"] != graph.rows[i]["output_ids"]
                    or row["arrival_ns"] != graph.bound(i, completed) or i not in completed):
                raise RuntimeError(f"release output or dependency differs for request {i}")
            if self.audit:
                hits = row["admission_hits"]
                if (len(hits) != row["preemptions"]+1 or hits[0][0] != row["admit_ns"]
                        or any(value < 0 for _, value in hits)):
                    raise RuntimeError(f"incomplete release admission history at request {i}")
                row["cumulative_hit_tokens"] = sum(value for _, value in hits)
        if (self.s.requests or self.s.running or self.s.waiting or self.s.kv_holding_waiting
                or self.s.deferred_waiting or self.pool.get_num_free_blocks() != len(self.pool.blocks)-1):
            raise RuntimeError("release scheduler failed to drain")
        counts = dict(logical_steps=self.calls, schedule_calls=self.s.current_step-initial,
                      schedule_source="scheduler.current_step", execute_model=self.calls)
        result = dict(rows=self.rows, audit=self.audit, spans=[], counters=counts, cold_start=True)
        if self.audit:
            counts.update(new_blocks=self.allocated, get_computed_blocks=self.lookups,
                          allocation_denials=self.rejections)
            result.update(steps=self.steps, resource_events=self.events)
        return result


def replay(llm, core, graph, spec, audit):
    start, cpu = perf_counter_ns(), process_time_ns()
    driver = Driver(core.scheduler, graph, spec, audit)
    with ExitStack() as hooks:
        core.model_executor.driver = driver
        hooks.callback(setattr, core.model_executor, "driver", None)
        if audit:
            driver.observe(hooks)
        result = driver.drive(llm)
    if not core.aborts_queue.empty():
        raise RuntimeError("release abort queue not drained")
    result.update(profile=spec, clock_rule="external-"+spec["kind"],
                  wall_ns=perf_counter_ns()-start, cpu_ns=process_time_ns()-cpu)
    return result
