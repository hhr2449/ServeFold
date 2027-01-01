"""Drive the wheel's synchronous frontend. The integer clock is external to vLLM."""
from collections import Counter
from contextlib import ExitStack
from heapq import heapify, heappop, heappush
from time import perf_counter_ns, process_time_ns

from ..native.contract import in_range
from ..native.pricing import Clock


class Driver:
    def __init__(self, scheduler, graph, spec, audit, *, fold, per_step, version):
        self.s = scheduler
        self.version = version
        self.fold = fold
        self.per_step = per_step
        self.spans = []
        self.reasons = Counter()
        self.covered = self.executions = 0
        self.span_allocations = None
        self.graph = graph
        self.fee = Clock(spec)
        self.record_shape = spec["kind"] == "linear"
        self.audit = audit
        self.index = {}
        self.request_keys = []
        self.rows = [None] * len(graph.rows)
        self.steps = []
        self.events = []
        self.victims = []
        self.reservations = {}
        self.withdrawals = []
        self.now = self.calls = self.empty_steps = 0
        self.updates = self.deliveries = 0
        self.unthrottled = 0
        self.pool = scheduler.kv_cache_manager.block_pool
        self.allocated = self.lookups = self.rejections = 0

    def observe(self, hooks, llm):
        """Read actual allocations and victim order. Never change a scheduling decision."""
        deliver = llm.output_processor.process_outputs

        def delivered(*args, **kw):
            answer = deliver(*args, **kw)
            self.deliveries += 1
            return answer

        hooks.callback(setattr, llm.output_processor, "process_outputs", deliver)
        llm.output_processor.process_outputs = delivered
        if not self.audit:
            return

        m = self.s.kv_cache_manager
        pool = self.pool
        alloc = pool.get_new_blocks
        lookup = m.get_computed_blocks
        reserve = m.allocate_slots
        preempt = self.s._preempt_request
        schedule = self.s.schedule
        update = self.s.update_from_output

        def scheduled(throttle_prefills):
            if throttle_prefills:
                raise RuntimeError("single-instance release received an external prefill throttle")
            self.unthrottled += 1
            return schedule(throttle_prefills)

        def updated(*args, **kw):
            answer = update(*args, **kw)
            self.updates += 1
            return answer

        def blocks(*args, **kw):
            answer = alloc(*args, **kw)
            self.allocated += len(answer)
            if self.span_allocations is not None:
                self.span_allocations[self.s.current_step] += len(answer)
            return answer

        def computed(*args, **kw):
            self.lookups += 1
            return lookup(*args, **kw)

        def slots(request, num_new_tokens, *args, **kw):
            free = pool.get_num_free_blocks()
            before = self.allocated
            answer = reserve(request, num_new_tokens, *args, **kw)
            if answer is None:
                self.rejections += 1
                self.events.append(dict(kind="allocation_denied", step=self.calls+1,
                    id=self.rows[self.index[request.request_id]]["id"], free_before=free,
                    computed=request.num_computed_tokens, requested=request.num_tokens,
                    full_isl=kw.get("full_sequence_must_fit", False)))
            else:
                self.reservations[request.request_id] = (num_new_tokens, self.allocated-before)
            return answer

        def victim(request, *args, **kw):
            event = dict(kind="preempt", step=self.calls+1,
                         id=self.rows[self.index[request.request_id]]["id"],
                         free_before=pool.get_num_free_blocks(), computed=request.num_computed_tokens,
                         emitted=request.num_output_tokens)
            # Priority can retract an earlier allocation in this same schedule.
            if request.request_id in self.reservations:
                event["retracted_new_blocks"] = self.reservations[request.request_id][1]
            result = preempt(request, *args, **kw)
            event["free_after"] = pool.get_num_free_blocks()
            self.events.append(event)
            self.victims.append(request.request_id)
            return result

        for obj, name, callback in ((pool, "get_new_blocks", blocks),
                                    (m, "get_computed_blocks", computed),
                                    (m, "allocate_slots", slots),
                                    (self.s, "schedule", scheduled),
                                    (self.s, "update_from_output", updated),
                                    (self.s, "_preempt_request", victim)):
            hooks.callback(setattr, obj, name, getattr(obj, name))
            setattr(obj, name, callback)

    def sample(self, plan):
        grants = plan.num_scheduled_tokens
        # Preemption and chunked prefill can progress without emitting tokens.
        # A single request's context length does not bound the whole queue.
        if not grants and not plan.preempted_req_ids:
            raise RuntimeError("no progress in release scheduler")
        self.calls += 1
        self.executions += 1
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
        if grants:
            end = in_range(self.now+self.fee.device_ns(pre, dec, kv))
        else:
            # A victim was released. EngineCore still consumes an empty
            # ModelRunnerOutput, but this round has no device charge.
            self.empty_steps += 1
            end = self.now
        if self.audit:
            if set(self.victims) != (plan.preempted_req_ids or set()):
                raise RuntimeError("release victim calls disagree with the scheduler result")
            for rid in self.victims:
                row = self.rows[self.index[rid]]
                row["preemptions"] += 1
                if rid in self.reservations:
                    if rid in grants:
                        raise RuntimeError("preempted allocation remained in the grant list")
                    tokens, blocks = self.reservations[rid]
                    self.withdrawals.append(dict(step=self.calls, id=row["id"],
                                                 tokens=tokens, new_blocks=blocks))
            step = dict(step=self.calls, start_ns=self.now, end_ns=end, grants=order,
                        victims=[self.rows[self.index[rid]]["id"] for rid in self.victims],
                        new_blocks=self.allocated-self.before_alloc,
                        free_after_alloc=self.pool.get_num_free_blocks())
            self.victims.clear()
            self.reservations.clear()
            if self.record_shape:
                step["price_shape"] = [pre, dec, kv]
            self.steps.append(step)
        self.now = end
        return result

    def reject(self, reason):
        self.reasons[reason] += 1
        return False

    def _deliver(self, rids, outputs, times):
        delivered = self.processor.process_outputs(outputs)
        if delivered.reqs_to_abort:
            raise RuntimeError("unexpected abort within decode span")
        for rid, chunk in zip(rids, delivered.request_outputs, strict=True):
            i = self.index[rid]
            row = self.rows[i]
            ids = chunk.outputs[0].token_ids
            if chunk.finished or int(chunk.request_id) != i or len(ids) != len(times):
                raise RuntimeError("release frontend did not deliver the expected decode tokens")
            row["output_ids"].extend(ids)
            row["token_ns"].extend(times)
            if self.audit:
                row["computed_tokens"] += len(times)

    def record_span(self, rids, n, past, pages):
        """Deliver a live, non-finishing decode span through the real frontend."""
        from vllm.v1.engine import EngineCoreOutput
        start = self.calls + 1
        width = len(rids)
        if (n <= 0 or not width or self.s.current_step != self.calls+n
                or list(rids) != [r.request_id for r in self.s.running]
                or sum(r.num_computed_tokens for r in self.s.running) != past+n*width):
            raise RuntimeError("release span differs from the running scheduler")
        outputs, members = [], []
        for rid in rids:
            i = self.index[rid]
            row = self.rows[i]
            first = len(row["output_ids"])
            req = self.s.requests[rid]
            if (req.num_output_tokens != first+n or req.num_tokens != req.num_computed_tokens+1
                    or first+n >= len(self.graph.rows[i]["output_ids"])):
                raise RuntimeError("release span crossed a decode or finish boundary")
            if not self.per_step:
                outputs.append(EngineCoreOutput(request_id=rid, new_token_ids=req.output_token_ids[first:]))
            members.append(row["id"])

        # Charge every covered step. Decode KV is measured after its grant.
        cost = self.fee.device_ns(0, width, past+width)
        slope = width*self.fee.dk
        if self.per_step:
            # Same live scheduler span, one real frontend batch per logical round.
            end = self.now
            times = []
            for j in range(1, n+1):
                if self.until_ns is not None and end >= self.until_ns:
                    raise RuntimeError("release span crossed a pending arrival")
                outputs = []
                for rid in rids:
                    i = self.index[rid]
                    pos = len(self.rows[i]["output_ids"])
                    token = self.s.requests[rid].output_token_ids[pos]
                    if token != self.graph.rows[i]["output_ids"][pos]:
                        raise RuntimeError("release decode token differs from script")
                    outputs.append(EngineCoreOutput(request_id=rid, new_token_ids=[token]))
                fee = cost if j == 1 else self.fee.device_ns(0, width, past+j*width)
                end = in_range(end+fee)
                self._deliver(rids, outputs, (end,))
                times.append(end)
        else:
            times = [self.now+j*cost+j*(j-1)//2*slope for j in range(1, n+1)]
            end = in_range(times[-1])
            if self.until_ns is not None and n > 1 and times[-2] >= self.until_ns:
                raise RuntimeError("release span crossed a pending arrival")
            self._deliver(rids, outputs, times)

        if self.audit:
            free = self.span_free
            if self.victims or self.allocated-self.before_alloc != pages:
                raise RuntimeError("unexpected preemption or page count in release span")
            for j, stamp in enumerate(times):
                opened = self.span_allocations.pop(start+j, 0)
                free -= opened
                step = dict(step=start+j, start_ns=times[j-1] if j else self.now,
                            end_ns=stamp, grants=[[key, 1] for key in members],
                            victims=[], new_blocks=opened, free_after_alloc=free,
                            free_after_finish=free)
                if self.record_shape:
                    step["price_shape"] = [0, width, past+(j+1)*width]
                self.steps.append(step)
            if self.span_allocations or self.pool.get_num_free_blocks() != free:
                raise RuntimeError("release span free-page mismatch")
            self.reservations.clear()
        self.spans.append(dict(start=start, length=n, members=members, pages=pages,
                               start_ns=self.now, end_ns=end, first_cost_ns=cost,
                               slope_ns=slope, start_kv=past+width, postprocess=n if self.per_step else 1))
        self.now = end
        self.calls += n
        self.covered += n

    def drive(self, llm):
        from vllm.sampling_params import SamplingParams, RequestOutputKind
        from vllm.v1.request import Request
        graph = self.graph
        if self.fold:
            from ._fold import try_advance
            self.processor = llm.output_processor
        pending = [(row["arrival_ns"], i) for i, row in enumerate(graph.rows) if not graph.parents[i]]
        heapify(pending)
        completed = {}
        initial = self.s.current_step
        while pending or llm.has_unfinished_requests():
            if not llm.has_unfinished_requests():
                self.now = max(self.now, pending[0][0])
            submitted = False
            while pending and pending[0][0] <= self.now:
                submitted = True
                at, i = heappop(pending)
                source = graph.rows[i]
                params = SamplingParams(max_tokens=len(source["output_ids"]), temperature=0.,
                                        ignore_eos=True, detokenize=False,
                                        output_kind=RequestOutputKind.DELTA)
                # A unique logical enqueue key keeps both the native priority
                # heap and its victim comparator independent of internal IDs.
                key = float(len(self.index)+1)
                priority = source.get("priority", 0)
                rid = llm.add_request(str(i), {"prompt_token_ids": source["prompt_ids"]},
                                      params, arrival_time=key, priority=priority)
                req = self.s.requests[rid]
                if (type(req) is not Request or req.priority != priority or req.arrival_time != key):
                    raise RuntimeError("release frontend altered the request priority or queue key")
                self.request_keys.append([source["id"], req.priority, req.arrival_time])
                self.index[rid] = i
                row = self.rows[i] = dict(id=source["id"], arrival_ns=at, submitted_ns=self.now,
                                          output_ids=[], token_ns=[])
                if self.audit:
                    row.update(admission_hits=[], preemptions=0, computed_tokens=0)
            prev = self.calls
            self.before_alloc = self.allocated
            if self.fold:
                if submitted:
                    self.reject("arrival")
                else:
                    self.until_ns = pending[0][0] if pending else None
                    if self.audit:
                        self.span_allocations = Counter()
                        self.span_free = self.pool.get_num_free_blocks()
                    advanced = try_advance(self, llm, self.until_ns)
                    self.span_allocations = None
                    if bool(advanced) != (self.calls > prev) or self.s.current_step != initial+self.calls:
                        raise RuntimeError("release span return disagrees with scheduler progress")
                    if advanced:
                        continue
            chunks = llm.step()
            if self.calls != prev+1 or self.s.current_step != initial+self.calls:
                raise RuntimeError("release frontend, scheduler and executor step counts differ")
            if self.audit:
                self.steps[-1]["free_after_finish"] = self.pool.get_num_free_blocks()
            for chunk in chunks:
                i = int(chunk.request_id)
                row = self.rows[i]
                ids = chunk.outputs[0].token_ids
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
        if (self.s.requests or self.s.get_request_counts() != (0, 0)
                or self.pool.get_num_free_blocks() != len(self.pool.blocks)-1):
            raise RuntimeError("release scheduler failed to drain")
        if self.executions+self.covered != self.calls:
            raise RuntimeError("incomplete release logical step accounting")
        counts = dict(logical_steps=self.calls, schedule_calls=self.executions,
                      empty_steps=self.empty_steps, external_charges=self.calls-self.empty_steps,
                      schedule_source="executor" if self.fold else "scheduler.current_step",
                      execute_model=self.executions)
        result = dict(rows=self.rows, audit=self.audit, spans=self.spans, counters=counts, cold_start=True,
                      queue_keys=self.request_keys)
        span_deliveries = self.covered if self.per_step else len(self.spans)
        if self.fold:
            counts.update(covered_steps=self.covered, span_deliveries=span_deliveries)
            result["reasons"] = dict(self.reasons)
        if self.audit or self.per_step:
            if self.deliveries != self.executions+span_deliveries:
                raise RuntimeError("incomplete release frontend delivery trace")
            counts["process_outputs"] = self.deliveries
        if self.audit:
            if (self.unthrottled != self.executions or self.updates != self.executions
                    or len(self.steps) != self.calls):
                raise RuntimeError("incomplete release schedule, delivery or logical trace")
            counts.update(unthrottled_steps=self.unthrottled,
                          new_blocks=self.allocated, get_computed_blocks=self.lookups,
                          update_from_output=self.updates,
                          allocation_denials=self.rejections)
            result.update(steps=self.steps, withdrawals=self.withdrawals, resource_events=self.events)
        return result


def replay(llm, core, graph, spec, audit, *, fold, per_step, version):
    start, cpu = perf_counter_ns(), process_time_ns()
    driver = Driver(core.scheduler, graph, spec, audit, fold=fold, per_step=per_step, version=version)
    with ExitStack() as hooks:
        core.model_executor.driver = driver
        hooks.callback(setattr, core.model_executor, "driver", None)
        if audit or per_step:
            driver.observe(hooks, llm)
        result = driver.drive(llm)
    if not core.aborts_queue.empty():
        raise RuntimeError("release abort queue not drained")
    result.update(profile=spec, clock_rule="external-"+spec["kind"],
                  wall_ns=perf_counter_ns()-start, cpu_ns=process_time_ns()-cpu)
    return result
