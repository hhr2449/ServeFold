"""Candidate for the pinned PR's Planner.blocked. Preserve the first-key baseline."""


def blocked_at_depth(s):
    if (not s.running or not s.waiting or s.kv_holding_waiting or s.deferred_waiting
            or not s.scheduler_reserve_full_isl or s.log_stats or s.connector):
        return False
    head=s.waiting.peek_request()
    if (head.status.name!="WAITING" or head.num_computed_tokens
            or head.num_in_flight_tokens or head.num_stale_output_tokens):
        return False
    manager=s.kv_cache_manager
    p=s.block_size
    required=(head.num_tokens+p-1)//p-manager.block_pool.get_num_free_blocks()
    if required<=0:
        return False
    if required>(head.num_tokens-1)//p:
        return True  # final prompt position cannot be reused
    group,=manager.coordinator.single_type_managers
    for r in s.running:
        # A deepest hit at depth >= required+t after t takes must have
        # a holder that already owned at least required physical pages.
        if len(group.req_to_blocks.get(r.request_id,()))<required:
            continue
        depth=min(required,len(r.block_hashes))
        if not depth or r.block_hashes[depth-1]==head.block_hashes[depth-1]:
            return False  # missing or compatible key, use native admission
    return True
