"""Out-of-process reference using the unmodified vLLM CPU release wheel."""
import json
import os
from pathlib import Path
import subprocess
import sys

__all__ = ["run", "Session"]


class ReleaseUnavailable(ImportError):
    """The selected interpreter or a required top-level package is absent."""


def _launch(version):
    env = os.environ.copy()
    env.pop("PYTHONHOME", None)
    if version is not None:
        env["SF29_RELEASE_VERSION"] = version
    env.update(PYTHONPATH=str(Path(__file__).resolve().parents[2]),
               PYTHONHASHSEED="510", HF_HUB_OFFLINE="1", DO_NOT_TRACK="1",
               VLLM_NO_USAGE_STATS="1", VLLM_TARGET_DEVICE="cpu", CUDA_VISIBLE_DEVICES="",
               VLLM_HOST_IP="127.0.0.1", GLOO_SOCKET_IFNAME="lo",
               VLLM_LOGGING_LEVEL="ERROR", TOKENIZERS_PARALLELISM="false",
               OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1",
               RAYON_NUM_THREADS="1", NUMEXPR_NUM_THREADS="1")
    python = env.get("SF29_RELEASE_PYTHON") or sys.executable
    try:
        return subprocess.Popen([python, "-BsPu", "-m", "sf29.release._child"],
                                env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    except FileNotFoundError as exc:
        raise ReleaseUnavailable(f"SF29_RELEASE_PYTHON not found: {python}") from exc


class Session:
    """Sequential calls in one worker. Every replay starts with a cold scheduler."""
    def __init__(self, *, version=None):
        self.version = version
        self._child = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        if self._child is not None:
            child, self._child = self._child, None
            child.stdin.close()
            child.stdout.close()
            status = child.wait()
            if status:
                raise RuntimeError(f"release worker exited with status {status}, see stderr")

    def run(self, case, audit=False, *, fold=False, per_step=False):
        if type(audit) is not bool or type(fold) is not bool or type(per_step) is not bool:
            raise ValueError("audit, fold and per_step must be boolean")
        if per_step and not fold:
            raise ValueError("per_step=True requires fold=True")
        request = json.dumps([case, audit, fold, per_step], allow_nan=False,
                             separators=(",", ":")).encode()
        if self._child is None:
            self._child = _launch(self.version)
        child = self._child
        child.stdin.write(request + b"\n")
        child.stdin.flush()
        line = child.stdout.readline()
        if not line:
            self.close()
            raise RuntimeError("release worker closed without a response")
        reply = json.loads(line)
        if "error" in reply:
            self.close()
            kind = {"ValueError": ValueError, "NotImplementedError": NotImplementedError,
                    "ReleaseUnavailable": ReleaseUnavailable}
            raise kind[reply["error"]](reply["message"])
        return reply["result"]


def run(case, audit=False, *, fold=False, per_step=False):
    with Session() as session:
        return session.run(case, audit, fold=fold, per_step=per_step)
