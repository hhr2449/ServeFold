"""Integer nanosecond validation for the pinned PR's LinearTimingProvider."""
from math import isqrt

STEP = 5_000_000
CLOCK = {"kind": "step", "step_ns": STEP}
PARAMS = ("base_ns", "prefill_token_ns", "decode_token_ns", "decode_kv_ns")
NATIVE = ("fixed_us", "prefill_us_per_token", "decode_us_per_req", "decode_us_per_kv_token")
LIMIT_NS = (2**21)*10**9


def profile(spec):
    if not isinstance(spec, dict) or "kind" not in spec:
        raise ValueError("clock requires a kind")
    if spec["kind"] == "step":
        if spec.keys() - {"kind", "step_ns"}:
            raise NotImplementedError("step clock only accepts step_ns")
        if type(spec.get("step_ns")) is not int or spec["step_ns"] <= 0:
            raise ValueError("step_ns must be a positive integer")
        return spec.copy()
    if spec["kind"] != "linear" or spec.keys() - {"kind", *PARAMS}:
        raise NotImplementedError("expected step or linear base_ns, prefill_token_ns, decode_token_ns, decode_kv_ns")
    terms = {k: spec.get(k, 0) for k in PARAMS}
    if any(type(v) is not int or v < 0 for v in terms.values()) or not terms["base_ns"]:
        raise ValueError("linear prices must be nonnegative integer ns with positive base_ns")
    return dict(kind="linear", **terms)


def provider_args(spec):
    if spec["kind"] == "step":
        return dict(fixed_us=spec["step_ns"]/1000)
    return {k: spec[p]/1000 for k, p in zip(NATIVE, PARAMS)}


class Clock:
    """Exact price and first arrival crossing for synchronous decoding."""
    def __init__(self, spec):
        self.base = spec["step_ns"] if spec["kind"] == "step" else spec["base_ns"]
        self.pt, self.dt, self.dk = (spec.get(k, 0) for k in PARAMS[1:])

    def device_ns(self, p, d, kv):
        return self.base + self.pt*p + self.dt*d + self.dk*kv

    def limit(self, width, past, n, gap_ns):
        first = self.device_ns(0, width, past + width)
        delta = width*self.dk
        if gap_ns is None or n*first + delta*n*(n-1)//2 < gap_ns:
            return n
        if gap_ns <= 0:
            return 0
        if not delta:
            return (gap_ns + first - 1)//first
        a = 2*first - delta
        t = (isqrt(a*a + 8*delta*gap_ns) - a)//(2*delta)
        return t + (t*first + delta*t*(t-1)//2 < gap_ns)


class Linear:
    """Check actual provider charges and price the bounded decode replay."""
    def __init__(self,spec):
        self.fee=Clock(spec)
        self.duration=0
        self.shape=None

    def observe(self,provider,hooks):
        estimate=provider.estimate
        def checked(step):
            # Never replace the native StepCost. Derive a separate integer
            # obligation from its real descriptor, also on preempted resumes.
            cost=estimate(step)
            kv=sum(r.num_computed_tokens+r.num_scheduled_tokens for r in step.requests if not r.is_prefill)
            self.shape=(step.num_prefill_tokens,step.num_decode_reqs,kv)
            self.duration=self.fee.device_ns(*self.shape)
            if cost.host_s or round(cost.device_s*1e9)!=self.duration:
                raise RuntimeError('PR LinearTimingProvider differs from the integer descriptor')
            return cost
        if 'estimate' in vars(provider):
            hooks.callback(setattr,provider,'estimate',vars(provider)['estimate'])
        else:
            hooks.callback(delattr,provider,'estimate')
        provider.estimate=checked

    def begin(self,width,past):
        self.width=width
        self.kv=past+width
        self.next_ns=self.fee.device_ns(0,width,self.kv)
        self.delta=width*self.fee.dk

    def replay_s(self):
        self.duration=self.next_ns
        self.shape=(0,self.width,self.kv)
        self.kv+=self.width
        self.next_ns+=self.delta
        return self.duration/1e9
