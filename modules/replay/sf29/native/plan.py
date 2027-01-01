"""Eligibility for the two bounded decode arms, synchronous PR #61506 only."""
from collections import Counter

STEP = 5_000_000


class Planner:
    def __init__(self, scheduler, mode):
        self.s = scheduler
        self.mode = mode
        self.reasons = Counter()
        self.until = None
        self.price = None

    def reject(self, reason):
        self.reasons[reason] += 1
        return 0

    def blocked(self):
        # A full-ISL head needs ceil(L/P) resident blocks after admission.
        # Idle hits cost a free block each on touch. No running owner can
        # supply even the first shared block when first chain keys differ.
        s = self.s
        head = s.waiting.peek_request()
        if (head.status.name != "WAITING" or head.num_computed_tokens
                or head.num_in_flight_tokens or head.num_stale_output_tokens
                or not s.scheduler_reserve_full_isl or s.log_stats or s.connector
                or not head.block_hashes):
            return False
        if head.num_tokens <= s.block_size*s.kv_cache_manager.block_pool.get_num_free_blocks():
            return False
        return all(r.block_hashes and r.block_hashes[0] != head.block_hashes[0]
                   for r in s.running)

    def __call__(self):
        s = self.s
        if s.deferred_waiting or s.kv_holding_waiting:
            return self.reject("waiting")
        if s.waiting and not (self.mode.endswith("_wait") and self.blocked()):
            return self.reject("waiting")
        if s.finished_req_ids or s.reset_preempted_req_ids:
            return self.reject("pending_worker_cleanup")
        if s._inflight_prefills:
            return self.reject("prefill")
        if len(s.running) > s.max_num_scheduled_tokens:
            return self.reject("budget")
        page = s.block_size
        n = min(r.max_tokens-r.num_output_tokens-1 for r in s.running)
        if n < 2:
            return self.reject("terminal_or_short")
        if self.until is not None:
            # The grant starting just before a new arrival remains valid.
            if self.price is None:
                n = min(n,(self.until + STEP-1)//STEP)
            else:
                past=sum(r.num_computed_tokens for r in s.running)
                n=self.price.fee.limit(len(s.running),past,n,self.until)
            if n < 2:
                return self.reject("arrival")
        growth = []
        for r in s.running:
            c = r.num_computed_tokens
            if (r.is_prefill_chunk or not r.num_output_tokens or r.num_preemptions
                or r.num_tokens != c+1 or r.num_stale_output_tokens
                or r.num_in_flight_tokens or r.next_decode_eligible_step > s.current_step+1):
                return self.reject("not_steady")
            grow = (-c)%page
            growth.append(grow)
            if self.mode.startswith("quiet"):
                n = min(n,grow,(grow-1)%page)
                if n < 2:
                    return self.reject("page_change")
        # Include one more grant for each running owner: this is when the
        # unmodified worker consumes the block delta. Running owners go
        # before waiting arrivals under both supported policies.
        rounds, extra = divmod(s.kv_cache_manager.block_pool.get_num_free_blocks(),
                               len(growth))
        n = min(n, rounds*page + sorted(growth)[extra]-1)
        if n < 2:
            return self.reject("capacity")
        return n
