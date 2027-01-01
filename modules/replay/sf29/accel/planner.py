"""V30 bounded decode planning. Derived from V27 Bound and V28 Trial.

Only the detached PREEMPTED gate varies. A planner belongs to one case.
"""
from collections import Counter

from ..native.plan import Planner


class DecodePlanner(Planner):
    def __init__(self, scheduler, runner, mode, step_ns, audit, local_interval):
        super().__init__(scheduler, mode)
        self.runner = runner
        self.step_ns = step_ns
        self.audit = audit
        self.local_interval = local_interval
        self.manager = scheduler.kv_cache_manager
        self.group, = self.manager.coordinator.single_type_managers
        self.allocate = self.manager.allocate_slots
        self.receipt = None
        self.stats = Counter()
        self.mark = None

    def observe(self, request, *args, **kw):
        """Observe the actual native attempt. Synthetic events use allocate directly."""
        result = self.allocate(request, *args, **kw)
        self.stats["observed_allocations"] += 1
        if (result is None and request.status.name == "PREEMPTED"
                and kw.get("full_sequence_must_fit") and not kw.get("reserved_blocks")
                and not kw.get("num_lookahead_tokens") and not kw.get("num_encoder_tokens")
                and not kw.get("num_external_computed_tokens") and not kw.get("delay_cache_blocks")):
            free = self.manager.block_pool.get_num_free_blocks()
            self.receipt = (self.s.current_step, request, request.num_tokens, free)
            self.stats["observed_denials"] += 1
        return result

    def _depth(self, head, deficit, reusable):
        """All hits that save free pages must come from a live owner."""
        self.stats["depth_checks"] += 1
        if deficit <= 0:
            return False
        if deficit > reusable:
            return True
        for r in self.s.running:
            self.stats["depth_owners"] += 1
            if len(self.group.req_to_blocks[r.request_id]) < deficit:
                continue
            k = min(deficit, len(r.block_hashes))
            if not k or r.block_hashes[k - 1] == head.block_hashes[k - 1]:
                return False
        return True

    def _expiry(self, head, reusable):
        # A publish can affect the waiting check in the very same schedule.
        # Return the number of grants strictly BEFORE the first possible one.
        p = self.s.block_size
        limit = None
        for r in self.s.running:
            self.stats["expiry_owners"] += 1
            k, rem = divmod(r.num_computed_tokens, p)
            if k >= reusable:
                continue
            if k and r.block_hashes[k - 1] != head.block_hashes[k - 1]:
                continue
            edge = p - 1 - rem
            if limit is None or edge < limit:
                limit = edge
        return limit

    def _gate(self, free, receipt, held):
        s = self.s
        if not s.waiting:
            return "empty", None
        if len(s.running) >= s.max_num_active_reqs:
            return "full", None
        # Native order is stable until the next arrival. A new priority head
        # may replace the denied request even without a release or a page event.
        head = s.waiting.peek_request()
        status = head.status.name
        if (status not in ("WAITING", "PREEMPTED")
                or self.group.req_to_blocks.get(head.request_id)
                or head.num_computed_tokens or head.num_in_flight_tokens
                or head.num_stale_output_tokens or head.num_output_placeholders):
            return None, None
        p = s.block_size
        # Only whole-page hits in this domain. A head with exactly one
        # position left would pass the hold, including a publish in this step.
        if held is not None and (head.num_tokens - 1) % p:
            return "prefill_hold", None
        deficit = (head.num_tokens + p - 1) // p - free
        reusable = (head.num_tokens - 1) // p
        if status == "WAITING":
            if self._depth(head, deficit, reusable):
                return "waiting_depth", None
        elif self.mode in ("depth", "hybrid") and self._depth(head, deficit, reusable):
            return "resume_depth", None
        if status == "PREEMPTED" and self.mode in ("carry", "hybrid"):
            self.stats["receipt_checks"] += 1
            if (receipt is not None and receipt[0] == s.current_step and receipt[1] is head
                    and receipt[2] == head.num_tokens and receipt[3] == free):
                self.stats["receipt_matches"] += 1
                return "denial", self._expiry(head, reusable)
        if held is not None and reusable:
            # L = hP + 1. A miss at h rules out a bypass only until the
            # next publish. get_cached_block is a read-only single-group lookup.
            self.stats["hold_key_reads"] += 1
            key = head.block_hashes[reusable - 1]
            if self.manager.block_pool.get_cached_block(key, [0]) is None:
                edge = min(p - 1 - r.num_computed_tokens % p for r in s.running)
                return "prefill_miss", edge
        return None, None

    def __call__(self):
        # Consume even if a cheaper check rejects or depth makes it redundant.
        receipt, self.receipt = self.receipt, None
        s = self.s
        owners = s.running
        self.stats["attempts"] += 1
        if receipt is not None and s.waiting and s.waiting.peek_request() is not receipt[1]:
            self.stats["denied_head_replaced"] += 1
        if s.deferred_waiting or s.kv_holding_waiting:
            return self.reject("waiting")
        if s.finished_req_ids or s.reset_preempted_req_ids or self.runner._pending_step is not None:
            return self.reject("pending_worker_cleanup")
        if s._inflight_prefills:
            return self.reject("prefill")
        if len(owners) > s.max_num_scheduled_tokens:
            return self.reject("budget")
        n = min(r.max_tokens - r.num_output_tokens - 1 for r in owners)
        if n < 2:
            return self.reject("terminal_or_short")
        if self.until is not None:
            if self.price is None:
                n = min(n, (self.until + self.step_ns - 1) // self.step_ns)
            else:
                past = sum(r.num_computed_tokens for r in owners)
                n = self.price.fee.limit(len(owners), past, n, self.until)
            if n < 2:
                return self.reject("arrival")

        # All proposed grants are nonempty. The first open schedule must
        # observe any admission or transition into the capacity escape.
        held = None
        if self.local_interval > 1 and s.waiting and not s.prefill_capacity_bound:
            held = s.last_prefill_step + self.local_interval - s.num_executed_steps - 1
            if held < 2:
                return self.reject("prefill_release")
            n = min(n, held)

        free = self.manager.block_pool.get_num_free_blocks()
        p = s.block_size
        need = resumed = 0
        for r in owners:
            c = r.num_computed_tokens
            if (r.is_prefill_chunk or not r.num_output_tokens or r.num_tokens != c + 1
                    or r.num_stale_output_tokens or r.num_in_flight_tokens
                    or r.num_output_placeholders or r.next_decode_eligible_step > s.current_step + 1
                    or len(self.group.req_to_blocks[r.request_id]) != (c + p - 1) // p):
                return self.reject("not_steady")
            resumed += r.num_preemptions > 0
            # Reserve the n+1st grant for EVERY incumbent. On a priority
            # allocation failure even a grant already issued can be revoked.
            need += (c + n + p) // p - (c + p - 1) // p
        gate, expiry = self._gate(free, receipt, held)
        if gate is None:
            return self.reject("waiting")
        # Match V28: whole span, then same-page fallback, then publication cut.
        fallback = need > free
        if fallback:
            n = min((-r.num_computed_tokens) % p for r in owners) - 1
            if n < 2:
                return self.reject("capacity")
        if expiry is not None and expiry < n:
            self.stats["publication_cuts"] += 1
            n = expiry
            if n < 2:
                return self.reject("publication")
        self.stats["steps_" + gate] += n
        self.stats["page_fallback_spans"] += fallback
        self.stats["resumed_owner_steps"] += resumed * n
        self.mark = dict(gate=gate, page_fallback=fallback, resumed=resumed,
                         publication_limit=expiry)
        if held is not None:
            self.mark["prefill_hold_limit"] = held
            self.stats["held_steps"] += n
        if self.audit and s.waiting:
            head = s.waiting.peek_request()
            self.mark["head_key"] = [head.priority, head.arrival_time]
        return n
