"""ServeFold's AISim 0.15.0 FPM adapter. The worker only reads local data."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time

REVISION = "d52be03b2c3b986921674122d5402eed6a2b8af2"
CELL = "Qwen--Qwen3-32B-FP8/h200-sxm/vllm/0.34.0/pure-tp2"
MODEL_REV = "aa55da1ecc13d006e8b8e4f54579b1ea8c3db2df"
MODEL_SHA = "e546dacd2c772660270233f5579e9ab923cc2a7ec5ed3c58c27c2bc62cbf5169"
MODEL_DIR = Path("model-configs/Qwen/Qwen3-32B-FP8")
FILES = {
    "fpm_forward_perf.parquet": "9daa1ac9e5ae0d3e485123c85008c3feed28da7a214c98cdfefa696503dce520",
    "fpm_forward_perf.metadata.json": "66389b3e01ed11e90bcd344eaeb320687be7987ed9483b76ea65775fd3231c1c",
}
HEADER = "\t".join(("SF18_FPM1", "0.15.0", "Qwen/Qwen3-32B-FP8", "h200_sxm", "vllm",
                    "0.34.0", "2", REVISION, FILES["fpm_forward_perf.parquet"]))
FIELDS = ("num_prefill_requests", "sum_prefill_tokens", "sum_prefill_kv_tokens",
          "num_decode_requests", "sum_decode_kv_tokens")


def verify(data, expected):
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"expected SHA-256 {expected}")


def fetch(folder):
    import urllib.request
    folder.mkdir(parents=True, exist_ok=True)
    url = f"https://huggingface.co/datasets/ai-dynamo/aisim-data/resolve/{REVISION}/data/fpm/{CELL}/fpm"
    for name, digest in FILES.items():
        with urllib.request.urlopen(f"{url}/{name}", timeout=60) as response:
            data = response.read()
        verify(data, digest)
        (folder / name).write_bytes(data)
    # Pin the model metadata as well. No weights or tokenizer are needed.
    cache = folder / MODEL_DIR
    (cache / MODEL_REV).mkdir(parents=True, exist_ok=True)
    (cache / "refs").mkdir(exist_ok=True)
    url = f"https://huggingface.co/Qwen/Qwen3-32B-FP8/resolve/{MODEL_REV}/config.json"
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read()
    verify(data, MODEL_SHA)
    (cache / MODEL_REV / "config.json").write_bytes(data)
    (cache / MODEL_REV / "hf_quant_config.json.absent").touch()
    (cache / "refs/main").write_text(MODEL_REV, encoding="ascii")
    (folder / "fees.tsv").write_text(HEADER + "\n", encoding="ascii")


def estimator(folder):
    os.environ["AISIM_DATA_OFFLINE"] = "1"
    os.environ["AISIM_DATA_CACHE"] = str(folder)
    from importlib.metadata import version
    import aisim_core
    if version("aisim") != "0.15.0":
        raise ValueError("expected aisim==0.15.0")
    for name, digest in FILES.items():
        verify((folder / name).read_bytes(), digest)
    cache = folder / MODEL_DIR
    verify((cache / MODEL_REV / "config.json").read_bytes(), MODEL_SHA)
    if (cache / "refs/main").read_text().strip() != MODEL_REV:
        raise ValueError("wrong model metadata revision")
    cfg = dict(model="Qwen/Qwen3-32B-FP8", system="h200_sxm", backend="vllm",
               backend_version="0.34.0", tp=2, moe_tp_size=2, moe_ep_size=1,
               kvcache_quant_mode="bfloat16", attention_backend="default",
               systems_paths=[str(Path(aisim_core.__file__).parent / "systems")],
               worker_type="aggregated", estimation_mode="fpm_interpolation",
               fallback_policy="deny", estimator_config={
                   "fpm_interpolation": {"fpm_parquet_path": str(folder / "fpm_forward_perf.parquet")}})
    return aisim_core.RustForwardPassPerfModel.best_available(json.dumps(cfg))


def metrics(key):
    return json.dumps({"scheduled_requests": dict(zip(FIELDS, key, strict=True))})


def duration_ns(ms):
    # Duration::try_from_secs_f64, nearest ns with ties to even.
    num, den = (ms / 1000.).as_integer_ratio()
    q, r = divmod(num * 1000000000, den)
    return q + int(2*r > den or (2*r == den and q & 1))


def price(model, key, replay=False):
    request = metrics(key)
    start = time.perf_counter_ns()
    ms = model.estimate_forward_pass_time_ms(request)
    elapsed = time.perf_counter_ns() - start
    if ms is None or not math.isfinite(ms) or ms <= 0:
        raise ValueError(f"no valid forward estimate for {key}")
    return (duration_ns(ms) if replay else round(ms * 1_000_000)), elapsed


def worker(path, replay=False):
    with path.open(encoding="ascii") as f:
        if f.readline().rstrip() != HEADER:
            raise ValueError("wrong AISim cell or revision")
    # Keep SDK startup messages off the wire.
    with os.fdopen(os.dup(1), "w", buffering=1) as wire:
        os.dup2(2, 1)
        model = estimator(path.parent)
        print("READY", file=wire)
        for line in sys.stdin:
            key = tuple(map(int, line.split()))
            print(*price(model, key, replay), file=wire)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["fetch", "worker", "replay-worker"])
    parser.add_argument("path", type=Path, help="fetch directory or worker manifest")
    args = parser.parse_args()
    if args.action == "fetch":
        fetch(args.path.resolve())
    else:
        worker(args.path.resolve(), args.action == "replay-worker")


if __name__ == "__main__":
    main()
