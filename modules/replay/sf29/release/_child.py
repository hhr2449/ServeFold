"""Private JSON-lines protocol. Keep both Python and native library logs off the reply fd."""
from importlib.util import find_spec
import json
import os
import sys
from time import process_time_ns


def main():
    with os.fdopen(os.dup(1), "wb") as out:
        os.dup2(2, 1)
        engine = None
        try:
            for line in sys.stdin.buffer:
                case, audit, fold, per_step = json.loads(line)
                start = process_time_ns()
                try:
                    from ._wheel import Engine
                    if engine is None:
                        engine = Engine()
                    result = engine.run(case, audit, fold=fold, per_step=per_step)
                except (ValueError, NotImplementedError, ModuleNotFoundError) as exc:
                    if isinstance(exc, ModuleNotFoundError):
                        if exc.name not in ("vllm", "torch", "triton") or find_spec(exc.name) is not None:
                            raise
                        kind = "ReleaseUnavailable"
                    else:
                        kind = "ValueError" if isinstance(exc, ValueError) else "NotImplementedError"
                    out.write(json.dumps(dict(error=kind, message=str(exc))).encode()+b"\n")
                    out.flush()
                    return
                result["release_runtime"]["worker_cpu_ns"] = process_time_ns()-start
                out.write(json.dumps(dict(result=result), allow_nan=False,
                                     separators=(",", ":")).encode()+b"\n")
                out.flush()
        finally:
            if engine is not None:
                engine.close()


if __name__ == "__main__":
    main()
