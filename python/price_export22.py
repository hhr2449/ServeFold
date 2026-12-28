"""Lossless export of the pinned A06 FPM coordinates. Does not call any predictor."""
from hashlib import sha256
from pathlib import Path
import struct
import sys

DIGEST = "743e8d1780dc28619ce57120722e696be39dc254b323b73a93ca40e404de6a9f"
SOURCE = {
    "fpm_forward_perf.parquet": "9daa1ac9e5ae0d3e485123c85008c3feed28da7a214c98cdfefa696503dce520",
    "fpm_forward_perf.metadata.json": "66389b3e01ed11e90bcd344eaeb320687be7987ed9483b76ea65775fd3231c1c",
    "model-configs/Qwen/Qwen3-32B-FP8/aa55da1ecc13d006e8b8e4f54579b1ea8c3db2df/config.json":
        "e546dacd2c772660270233f5579e9ab923cc2a7ec5ed3c58c27c2bc62cbf5169",
}

def export(root, out):
    from pyarrow.parquet import ParquetFile
    root = Path(root)
    for name, digest in SOURCE.items():
        if sha256((root / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"incorrect H200 TP2 source {name}")
    columns = ["batch_size", "total_prefill_tokens", "total_kv_read_tokens", "latency_ms"]
    with ParquetFile(root / "fpm_forward_perf.parquet") as parquet:
        t = parquet.read(columns=columns, use_threads=False)
    records = sorted(zip(*(t[c].to_pylist() for c in columns), strict=True))
    payload = b"".join(struct.pack("<IIId", *row) for row in records)
    if sha256(payload).hexdigest() != DIGEST:
        raise ValueError("noncanonical FPM table")
    with Path(out).open("xb") as f:
        f.write(payload)
    return DIGEST

if __name__ == "__main__":
    print(export(*sys.argv[1:]))
