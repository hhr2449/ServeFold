"""Stable synchronous decode in the two pinned CPU wheels, with their own KV pool."""


def try_advance(driver, llm, until_ns):
    s = driver.s
    width, waiting = s.get_request_counts()
    if not width or s.finished_req_ids or s.reset_preempted_req_ids:
        return driver.reject("lifecycle")
    if s._inflight_prefills or s.defer_block_free or s.num_lookahead_tokens:
        return driver.reject("prefill_or_deferred")
    # Both wheels stop before inspecting a waiting head at the sequence cap.
    # Exclude skipped/holding/deferred queues from that argument.
    if (waiting != len(s.waiting) or (waiting and width < s.max_num_running_reqs)
            or (driver.version == "0.31.0+cpu" and s.deferred_waiting)):
        return driver.reject("waiting")
    if width > s.max_num_scheduled_tokens:
        return driver.reject("budget")

    manager = s.kv_cache_manager
    group, = manager.coordinator.single_type_managers
    p = s.block_size
    n = min(r.max_tokens - r.num_output_tokens - 1 for r in s.running)
    if n < 2:
        return driver.reject("terminal_or_short")
    past = sum(r.num_computed_tokens for r in s.running)
    if until_ns is not None:
        n = driver.fee.limit(width, past, n, until_ns - driver.now)
        if n < 2:
            return driver.reject("arrival")

    free = driver.pool.get_num_free_blocks()
    margins = []
    for r in s.running:
        c = r.num_computed_tokens
        if (not r.num_output_tokens or r.is_prefill_chunk or r.num_tokens != c + 1
                or r.num_in_flight_tokens or r.num_stale_output_tokens
                or r.num_output_placeholders or r.next_decode_eligible_step > s.current_step + 1
                or len(group.req_to_blocks[r.request_id]) != (c + p - 1) // p):
            return driver.reject("not_steady")
        margins.append((-c) % p)

    # In each cycle of P rounds each member opens exactly one block. Cut
    # BEFORE the entire first unaffordable round, including all tied opens.
    # The script executor has no device page-table suffix to splice, so the
    # very next real schedule may preempt or revoke any member.
    cycles, index = divmod(free, width)
    if cycles * p < n:
        n = min(n, cycles * p + sorted(margins)[index])
        if n < 2:
            return driver.reject("capacity")

    first = s.current_step
    owners = []
    phases = {}
    pages = 0
    for r, margin in zip(s.running, margins, strict=True):
        c = r.num_computed_tokens
        script = driver.graph.rows[driver.index[r.request_id]]["output_ids"]
        start = r.num_output_tokens
        owners.append((r, c, start, script))
        pages += (c + n + p - 1) // p - (c + p - 1) // p
        # Publish a completed block, or open the next one. Keep running
        # order even when one owner's publication ties another's opening.
        for phase in (margin, (margin - 1) % p):
            if phase < n:
                phases.setdefault(phase, []).append(owners[-1])

    def advance_to(r, c, start, script, t):
        end = start + t
        if r.num_output_tokens < end:
            r.append_output_token_ids(script[r.num_output_tokens:end])
        r.num_computed_tokens = c + t

    ordered = sorted(phases.items())
    for base in range(0, n, p):
        for phase, entries in ordered:
            t = base + phase
            if t >= n:
                break
            s.current_step = first + t + 1
            for entry in entries:
                advance_to(*entry, t)
                if manager.allocate_slots(entry[0], 1) is None:
                    raise RuntimeError("release decode exceeded the proven page budget")
            s._get_new_block_ids_to_zero()
    if free - driver.pool.get_num_free_blocks() != pages:
        raise RuntimeError("release decode page count differs from the physical pool")

    for entry in owners:
        advance_to(*entry, n)
    s.current_step = first + n
    s.prefill_capacity_bound = bool(waiting)
    rids = [r.request_id for r in s.running]
    if not s.use_v2_model_runner:
        s.prev_step_scheduled_req_ids.clear()
        s.prev_step_scheduled_req_ids.update(rids)
    driver.record_span(rids, n, past, pages)
    return True
