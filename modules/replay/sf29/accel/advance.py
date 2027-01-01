"""V27 suffix handoff on either pinned synchronous simulated worker."""


def install(core, runner, report, planner):
    import torch
    from vllm.v1.engine import EngineCoreOutput, EngineCoreOutputs

    s = core.scheduler
    group = planner.group
    p = s.block_size
    clock = runner.clock
    price = planner.price
    native, schedule = core.step_fn, s.schedule
    offsets = {}
    replay = None
    stats = planner.stats
    # e14cdc39 counts schedules only. a772dcc2 also counts nonempty grants.
    counts_grants = hasattr(s, "num_executed_steps")

    def splice(*args, **kw):
        plan = schedule(*args, **kw)
        if not offsets:
            if plan.preempted_req_ids:
                stats["preempting_schedules"] += 1
                if not plan.total_num_scheduled_tokens:
                    stats["empty_preemption_schedules"] += 1
            return plan
        cached = plan.scheduled_cached_reqs
        # V2 puts both new and resuming requests in scheduled_new_reqs.
        if (plan.preempted_req_ids or cached.req_ids != list(offsets)
                or any(plan.num_scheduled_tokens[rid] != 1 for rid in offsets)):
            raise RuntimeError("decode handoff lost or reordered an incumbent")
        for j, rid in enumerate(cached.req_ids):
            # Read only after the real schedule. This suffix INCLUDES any
            # new page opened by that schedule, so replace rather than append.
            blocks = group.req_to_blocks[rid]
            suffix = [b.block_id for b in blocks[offsets[rid]:]]
            cached.new_block_ids[j] = (suffix,) if suffix else None
            stats["handoff_pages"] += len(suffix)
        offsets.clear()
        stats["handoffs"] += 1
        return plan

    def check_worker(r, i, blocks):
        state = runner.req_states
        table = runner.block_tables
        if (int(state.total_len.gpu[i]) != r.num_tokens
                or int(state.prompt_len.gpu[i]) != r.num_prompt_tokens
                or int(state.num_computed_tokens.gpu[i]) != r.num_computed_tokens
                or int(state.prefill_len.np[i]) >= r.num_tokens
                or int(state.last_sampled_tokens[i, 0]) != r.all_token_ids[-1]
                or table.block_tables[0].gpu[i, :len(blocks)].tolist() !=
                [b.block_id for b in blocks]):
            raise RuntimeError(f"worker not synchronized at decode entry for {r.request_id}")
        stats["worker_checks"] += 1

    @torch.inference_mode()
    def advance(n):
        states = runner.req_states
        trace = runner.sampler.trace_replay_state
        rows = []
        phases = {}
        need = 0
        for r in s.running:
            rid = r.request_id
            i = states.req_id_to_index[rid]
            c = r.num_computed_tokens
            blocks = group.req_to_blocks[rid]
            if (int(trace.trace_len.np[i]) != r.max_tokens
                    or int(runner.block_tables.num_blocks.np[0, i]) != len(blocks)):
                raise RuntimeError(f"trace or physical page cursor mismatch for {rid}")
            if planner.audit:
                check_worker(r, i, blocks)
            start = r.num_output_tokens
            tokens = trace.trace_token_ids.gpu[i, start:start + n].to(torch.int64)
            rows.append((r, i, c, tokens))
            need += (c + n + p - 1) // p - len(blocks)
            # Open or publish. Same-phase events retain scheduler order.
            for phase in ((-c) % p, (-c - 1) % p):
                if phase < n:
                    phases.setdefault(phase, []).append((r, c))
        if price is not None:
            price.begin(len(rows), sum(row[2] for row in rows))

        first = s.current_step
        columns = []
        for r, _, _, tokens in rows:
            ids = tokens.tolist()
            columns.append(ids)
            offsets[r.request_id] = len(group.req_to_blocks[r.request_id])
            # Materialize keys, never publish a block ahead of its grant.
            r.append_output_token_ids(ids[:-1])
        events = 0
        ordered = sorted(phases.items())
        for base in range(0, n, p):
            for phase, owners in ordered:
                t = base + phase
                if t >= n:
                    break
                s.current_step = first + t + 1
                for r, c in owners:
                    r.num_computed_tokens = c + t
                    if planner.allocate(r, 1) is None:
                        raise RuntimeError("bounded decode exhausted native KV capacity")
                    events += 1
        if sum(len(group.req_to_blocks[k]) - b for k, b in offsets.items()) != need:
            raise RuntimeError("native page growth differs from the decode bound")

        for (r, _, c, _), ids in zip(rows, columns, strict=True):
            r.num_computed_tokens = c + n
            r.append_output_token_ids(ids[-1])
        width = len(rows)
        runner.postprocess_sampled(
            torch.tensor([row[1] for row in rows]),
            torch.stack([row[3] for row in rows]),
            torch.full((width,), n, dtype=torch.int32),
            torch.zeros(width, dtype=torch.int32),
            torch.arange(0, (width + 1) * n, n, dtype=torch.int32))
        s.current_step = first + n
        if counts_grants:
            s.num_executed_steps += n
        # With local gating and a waiting head we either stay held (false)
        # or stay capacity-bound (true). The transition runs natively.
        # Without waiters the flag is always false after a pure decode step.
        if planner.local_interval == 1 or not s.waiting:
            s.prefill_capacity_bound = bool(s.waiting)
        runner._step_index += n
        report(dict(start=first + 1, length=n, members=list(offsets), pages=need,
                    events=events, postprocess=1, **planner.mark))
        stats["allocator_events"] += events
        return zip(*columns, strict=True)

    def step():
        nonlocal replay
        if replay is None and not offsets and s.running:
            n = planner()
            if n:
                replay = advance(n)
        if replay is None:
            return native()
        tokens = next(replay, None)
        if tokens is None:
            # Even an all-in-page span has to return to the native scheduler.
            replay = None
            result = native()
            if offsets:
                raise RuntimeError("missing native page-table handoff")
            return result
        seconds = price.replay_s() if price is not None else planner.step_ns / 1e9
        clock.sleep_until(runner._run_pipeline(clock.now(), seconds))
        outputs = [EngineCoreOutput(request_id=k, new_token_ids=[x])
                   for k, x in zip(offsets, tokens, strict=True)]
        return {0: EngineCoreOutputs(outputs=outputs)}, False

    s.schedule = splice
    core.step_fn = step
