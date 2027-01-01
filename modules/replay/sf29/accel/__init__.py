"""V30 bounded decode on a serial sf29.native Session."""
from contextlib import ExitStack
from threading import Lock

from .advance import install
from .planner import DecodePlanner

__all__ = ["run", "fallback_reason"]
_MODES = ("page", "depth", "carry", "hybrid")
_ACTIVE = Lock()


def fallback_reason(sess):
    """Inspect an open native Session without installing hooks or running a case."""
    from ..native.engine import depth_fallback

    reason = depth_fallback(sess)
    if reason:
        return reason
    from vllm.v1.core.sched.request_queue import FCFSRequestQueue, PriorityRequestQueue

    s, runner = sess.core.scheduler, sess.runner
    queues = {"fcfs": FCFSRequestQueue, "priority": PriorityRequestQueue}
    policy = s.policy.value
    if policy not in queues or not isinstance(s.waiting, queues[policy]) or s.defer_block_free:
        return "requires the native FCFS or priority queue with immediate block release"
    if runner.num_speculative_steps or runner._kv_transfers is not None or runner.step_log:
        return "requires direct trace replay without speculation, transfers or step logging"
    return None


def _replace(stack, obj, name, value):
    # Restore descriptor lookup too, not an instance copy of a bound method.
    if name in vars(obj):
        stack.callback(setattr, obj, name, vars(obj)[name])
    else:
        stack.callback(delattr, obj, name)
    setattr(obj, name, value)


def run(sess, case, mode, audit):
    """Return the native receipt plus the effective policy and its work counts."""
    if mode not in _MODES:
        raise ValueError(f"expected one of {_MODES}")
    from ..native import engine, span

    with ExitStack() as hooks:
        if not _ACTIVE.acquire(blocking=False):
            raise RuntimeError("accelerated calls must be serial")
        hooks.callback(_ACTIVE.release)
        reason = fallback_reason(sess)
        scheduler = sess.core.scheduler
        actual = dict(policy=scheduler.policy.value, queue=type(scheduler.waiting).__name__,
                      long_prefill_token_threshold=scheduler.scheduler_config.long_prefill_token_threshold,
                      local_prefill_interval=sess.runtime["local_prefill_interval"],
                      executed_step_counter=hasattr(scheduler, "num_executed_steps"))
        if reason:
            result = sess.run(case, "native", audit)
            result["fallback"] = reason
            result["acceleration"] = dict(requested=mode, effective="native", fallback=reason,
                                          control=actual)
            return result

        planner = DecodePlanner(scheduler, sess.runner, mode, sess._spec.get("step_ns"),
                                audit, actual["local_prefill_interval"])

        def factory(s, name):
            if s is not scheduler or name != "events_depth":
                raise RuntimeError("unexpected native planner binding")
            return planner

        _replace(hooks, engine, "DepthPlanner", factory)
        _replace(hooks, span, "install", install)
        if mode in ("carry", "hybrid"):
            _replace(hooks, planner.manager, "allocate_slots", planner.observe)
        result = sess.run(case, "events_depth", audit)

    stats = planner.stats
    if stats["handoffs"] != len(result["spans"]):
        raise RuntimeError("an accelerated interval did not return to native execution")
    result["backend"] = "pr:" + mode
    result["acceleration"] = dict(requested=mode, effective=mode, fallback=None,
                                  control=actual, work=dict(stats))
    return result
