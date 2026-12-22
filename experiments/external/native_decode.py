"""Run the released Python simulator, then isolate its steady decode operation."""
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
import ast
import inspect
import json
import sys
import textwrap

import simpy
from disagg_sim.sim import FastDecodeInstance, SimConfig, simulate
from disagg_sim.workload import Request


def remove_intervals():
    """Drop only the two ITL materialization calls in the in-memory commit method."""
    commit = FastDecodeInstance.commit
    tree = ast.parse(textwrap.dedent(inspect.getsource(commit)))
    removed = []

    class OmitITL(ast.NodeTransformer):
        def visit_Expr(self, node):
            call = node.value
            if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and ast.unparse(call.func.value)=='r.itls'):
                removed.append(call.func.attr)
                return None
            return node

    tree = OmitITL().visit(tree)
    assert removed==['append','extend']
    ns = {}
    exec(compile(tree, '<summary-only>', 'exec'), commit.__globals__, ns)
    FastDecodeInstance.commit = ns['commit']


def full(requests):
    cfg = SimConfig(fast_forward=True, max_decode_batch=64, sample_dt=0.25)
    result = simulate(cfg, requests)
    assert not result.rejected
    return dict(mode='original', units='s', horizon=result.horizon,
                decode_steps=result.instances[-1].steps, link_transfers=result.link.transfers,
                requests=[asdict(r) for r in result.requests])


class PositionClock:
    # Encode 40000*b + sum(prompt+tokens_out) in flops/4. No GPU estimate.
    model = SimpleNamespace(matmul_params=80000, n_layers=1, d_model=1,
                            weight_bytes_total=0, kv_bytes_per_token=1)
    idle_w = 0
    kv_capacity_tokens = 131072*16

    def step_time(self, flops, num_bytes):
        return 5000000+flops//4, 0, 0, 'compute'


def segment(requests, extra_ns):
    initial = requests if extra_ns is None else requests[:1]
    first = 5000000+sum(40000*r.prompt_len + r.prompt_len*(r.prompt_len+1)//2 for r in initial)
    env = simpy.Environment(initial_time=first)
    done, events = env.event(), []

    def finish(r, t):
        r.finish = t
        events.append([r.rid, t])
        if len(events)==len(requests):
            done.succeed()

    sim = SimpleNamespace(cfg=SimpleNamespace(max_decode_batch=64), env=env, cost_for=lambda role:PositionClock(),
                          finish=finish, tracer=SimpleNamespace(enabled=False))
    instance = FastDecodeInstance(sim,0)
    for r in initial:
        instance.emit_first_token(r)
        instance.submit(r)
    if extra_ns is not None:
        def arrive():
            yield env.timeout(5000000+40000+initial[0].prompt_len+1+extra_ns)
            instance.emit_first_token(requests[1])
            instance.submit(requests[1])
        env.process(arrive())
    env.run(until=done)
    assert not instance.running and instance.kv_used==0
    return dict(mode='position_adapter', units='ns', first=first, steps=instance.steps,
                end=instance.step_end[-1], done=events, requests=[asdict(r) for r in requests])


if __name__=='__main__':
    mode, src, dst = sys.argv[1:]
    if mode=='summary':
        remove_intervals()
    rows = [tuple(map(int, line.split()[2:4])) for line in Path(src).read_text().splitlines()[:64]]
    batch = [Request(i,0,p,d) for i,(p,d) in enumerate(rows)]
    if mode=='original':
        result = full(batch)
    else:
        edges = [segment([Request(0,0,17,6),Request(1,0,32,3)], offset) for offset in (-1,0,1)]
        result = dict(cohort=segment(batch,None), edge_minus_equal_plus=edges,
                      simultaneous=segment([Request(i,0,16,d) for i,d in enumerate([5,3,5,4,5])],None))
    with Path(dst).open('w') as stream:
        json.dump(result, stream, separators=(',',':'))
    print(json.dumps(dict(mode=mode, input=src, n=len(rows), bytes=Path(dst).stat().st_size)))
