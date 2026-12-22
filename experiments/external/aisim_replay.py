"""Use the released AISim Rust Replay entry point. Inputs have exogenous arrivals."""
import json
from pathlib import Path
import sys
from time import perf_counter_ns


def config(trace, blocks, batch, budget, apc):
    rank = dict(
        backend="vllm", max_num_batched_tokens=budget, max_num_seqs=batch, max_model_len=262144,
        block_size=16, num_gpu_blocks=blocks, enable_prefix_caching=apc,
        async_scheduling=False, prefill_schedule_interval=1, prefill_decode_interval=0,
        enable_chunked_prefill=True, timing_model=dict(type="fixed", prefill_ms=5, decode_ms=5),
    )
    spec = dict(
        version=1, topology={"kind": "aggregated", "workers": {"initial_workers": 1, "startup_delay_ms": 0.0}},
        engine=dict(dp_size=1, tensor_parallel_size=1, prefill_context_parallel_size=1,
                    num_gpu_blocks_is_explicit=True, rank=rank),
        adapters={"placement": {"provider": "round_robin", "config": None},
                  "scaling": {"provider": "none", "config": None}},
        max_sim_time_ms=None, max_in_flight=None, record_per_request=True, sla={}, requests=[],
    )
    traffic = dict(source_type="trace", load_type="trace_timestamps", trace_format="mooncake",
                   trace_paths=[trace], trace_path=trace, trace_block_size=16)
    return dict(spec=spec, traffic=traffic, capture_telemetry=True, telemetry_sample_interval_ms=50)


def convert(src, dest):
    index = {}
    with src.open() as lines, dest.open('w') as out:
        for rid, line in enumerate(lines):
            tree, t, p, d, deps, h, *pages = map(int, line.split())
            assert tree == -1 and deps == 0 and h == len(pages)
            hashes = []
            parent = 0
            for j in range((p+15)//16):
                label = pages[j] if j < h else -(rid+1)
                parent = index.setdefault((parent, label), len(index)+1)
                hashes.append(parent)
            print(json.dumps(dict(request_id=f"r{rid}", timestamp=t/1e6, input_length=p, output_length=d,
                                  hash_ids=hashes), separators=(",", ":")), file=out)


def main(src, dest, blocks, batch, budget, apc):
    from aisim import _runtime
    trace = dest / "trace.jsonl"
    t0 = perf_counter_ns()
    convert(src, trace)
    cfg = json.dumps(config(str(trace), blocks, batch, budget, bool(apc)))
    (dest / "config.json").write_text(cfg)
    t1 = perf_counter_ns()
    raw = _runtime.run_replay_json(cfg)
    t2 = perf_counter_ns()
    (dest / "result.json").write_text(raw)
    print(json.dumps(dict(convert_ns=t1-t0, runtime_ns=t2-t1, bytes=len(raw))))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), *map(int, sys.argv[3:]))
