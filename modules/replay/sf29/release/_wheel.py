"""Release-only child. Based on V25 C/_wheel, resident and V26 C/R/drive_r."""
from concurrent.futures import Future
from hashlib import sha256
from importlib.metadata import distribution, PackageNotFoundError, version
from importlib.util import find_spec
import json
import os
from pathlib import Path
import sys
from time import perf_counter_ns

from ..native.contract import validate, context_for, config_for
from ..native.pricing import profile
from ._replay import replay

ROOT = Path(__file__).resolve().parent
VERSION = os.environ.get("SF29_RELEASE_VERSION", "0.31.0+cpu")
if VERSION not in ("0.31.0+cpu", "0.30.0+cpu"):
    raise NotImplementedError(f"unsupported CPU release {VERSION}")
V030 = VERSION == "0.30.0+cpu"
PINS = json.loads((ROOT / ("pins030.json" if V030 else "pins.json")).read_bytes())


def _source():
    if not __debug__:
        raise NotImplementedError("release scheduler needs Python without -O")
    try:
        wheel = distribution("vllm")
    except PackageNotFoundError as exc:
        raise NotImplementedError(f"install vllm {VERSION} in SF29_RELEASE_PYTHON") from exc
    root = Path(wheel.locate_file("vllm")).resolve()
    spec = find_spec("vllm")
    if (wheel.version != VERSION or spec is None or not spec.origin
            or Path(spec.origin).resolve() != root / "__init__.py"):
        raise NotImplementedError(f"expected vllm {VERSION} from its CPU wheel, no source overlay")
    for name, digest in PINS.items():
        path = root / name
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != digest:
            raise NotImplementedError(f"vllm {VERSION} release source differs at {name}")
    return root


SOURCE = _source()
import torch
from vllm.engine.arg_utils import EngineArgs
from vllm.platforms import current_platform
from vllm.v1.core.sched.request_queue import FCFSRequestQueue, PriorityRequestQueue, SchedulingPolicy
from vllm.v1.core.sched.scheduler import Scheduler
from vllm.v1.engine.core import EngineCore
from vllm.v1.engine.llm_engine import LLMEngine
from vllm.v1.kv_cache_interface import FullAttentionSpec
from vllm.v1.outputs import ModelRunnerOutput

if torch.version.cuda is not None or not current_platform.is_cpu():
    raise NotImplementedError("release requires CPU-only Torch and vLLM")


class ScriptExecutor:
    """Replace the device only. EngineCore still calls schedule and update_from_output."""
    supported_tasks = ("generate",)

    def __init__(self, config):
        model = config.model_config
        hf = model.hf_text_config
        self.layers = hf.num_hidden_layers
        self.blocks = config.cache_config.num_gpu_blocks_override
        self.spec = FullAttentionSpec(block_size=config.cache_config.block_size,
                                      num_kv_heads=hf.num_key_value_heads,
                                      head_size=model.get_head_size(), dtype=model.dtype)
        self.driver = None

    def get_kv_cache_specs(self):
        return [{f"model.layers.{i}.self_attn.attn": self.spec for i in range(self.layers)}]

    def get_supported_kv_cache_layouts(self):
        return [["LBNHC"]]

    def set_kv_cache_layout(self, name):
        if name != "LBNHC":
            raise NotImplementedError(f"unsupported KV layout {name}")

    def determine_available_memory(self):
        return [self.layers * self.blocks * self.spec.page_size_bytes]

    def initialize_from_config(self, caches):
        cache, = caches
        if cache.num_blocks != self.blocks or len(cache.kv_cache_groups) != 1:
            raise RuntimeError("unexpected release KV configuration")

    def compile_or_warm_up_model(self):
        pass

    def reset_mm_cache(self):
        pass

    def shutdown(self):
        pass

    def execute_model(self, plan, *, non_block):
        if not non_block:
            raise RuntimeError("unexpected blocking device call")
        ids = list(plan.num_scheduled_tokens)
        samples = self.driver.sample(plan)
        f = Future()
        f.set_result(ModelRunnerOutput(req_ids=ids, req_id_to_index={rid: i for i, rid in enumerate(ids)},
                                       sampled_token_ids=samples))
        return f


def _build(cfg):
    # 0.30 caps even a single request and has no adaptive setting.
    settings = {} if V030 else dict(long_prefill_token_threshold_adaptive=False)
    args = EngineArgs(model=str(ROOT / "model"), skip_tokenizer_init=True,
                      enforce_eager=True, dtype="float32", seed=510,
                      max_model_len=context_for(cfg), max_num_seqs=cfg["max_seqs"],
                      max_num_batched_tokens=cfg["budget"], block_size=cfg["page_size"],
                      num_gpu_blocks_override=cfg["pages"]+1,
                      scheduling_policy=cfg["policy"],
                      long_prefill_token_threshold=cfg["long_prefill_token_threshold"],
                      prefill_schedule_interval=cfg["prefill_schedule_interval"],
                      scheduler_reserve_full_isl=cfg["full_isl"], watermark=0.0,
                      enable_prefix_caching=cfg["apc"], enable_chunked_prefill=True,
                      async_scheduling=False, disable_log_stats=True, **settings)
    return LLMEngine(args.create_engine_config(), ScriptExecutor, log_stats=False,
                     multiprocess_mode=False)


def _runtime(core, cfg):
    for name in PINS:
        module = sys.modules.get("vllm." + name[:-3].replace("/", "."))
        if module is None or Path(module.__file__).resolve() != SOURCE / name:
            raise RuntimeError(f"missing or mixed release module {name}")
    s = core.scheduler
    m = s.kv_cache_manager
    pool = m.block_pool
    device = core.model_executor
    policy = SchedulingPolicy(cfg["policy"])
    queue = PriorityRequestQueue if policy is SchedulingPolicy.PRIORITY else FCFSRequestQueue
    secondary = s.skipped_waiting if V030 else s.kv_holding_waiting
    adaptive = None if V030 else s.adaptive_long_prefill_threshold
    # The pinned scheduler only consumes a DP throttle from EngineCore.
    # A DP core can also return False on its first step, so check the class.
    if (type(core) is not EngineCore or core.vllm_config.parallel_config.data_parallel_size != 1
            or hasattr(s, "local_prefill_interval") or s.current_step or s.prefill_capacity_bound):
        raise RuntimeError("expected a cold, single-instance release scheduler without local cadence")
    throttle = core._should_throttle_prefills()
    if throttle:
        raise RuntimeError("unexpected external prefill throttle")
    actual = dict(page_size=s.block_size, pages=pool.get_num_free_blocks(),
                  max_seqs=s.max_num_running_reqs, budget=s.max_num_scheduled_tokens,
                  policy=s.policy.value,
                  long_prefill_token_threshold=s.scheduler_config.long_prefill_token_threshold,
                  prefill_schedule_interval=s.scheduler_config.prefill_schedule_interval,
                  apc=pool.enable_caching, full_isl=s.scheduler_reserve_full_isl)
    if (actual != cfg or len(pool.blocks) != cfg["pages"]+1 or not pool.null_block.is_null
            or s.requests or len(pool.cached_block_hash_to_block) or pool.cached_block_hashes_by_block
            or (not V030 and s.max_num_active_reqs != cfg["max_seqs"]) or s.scheduler_config.watermark
            or s.scheduler_config.max_num_batched_tokens != cfg["budget"]
            or not s.scheduler_config.enable_chunked_prefill or core.async_scheduling
            or type(s) is not Scheduler or s.policy is not policy
            or s.scheduler_config.policy != policy.value or adaptive
            or type(s.waiting) is not queue or type(secondary) is not queue
            or s.max_model_len != context_for(cfg)
            or m.enable_caching != cfg["apc"] or (core.request_block_hasher is not None) != cfg["apc"]
            or len(m.coordinator.single_type_managers) != 1
            or s.hash_block_size != cfg["page_size"] or pool.hash_block_size != s.hash_block_size
            or device.spec.block_size != s.block_size or device.layers != 1
            or core.vllm_config.model_config.get_vocab_size() != 8192):
        raise RuntimeError(f"release engine configuration drift: {actual}")
    return dict(config=actual, physical_pages=len(pool.blocks), hash_block_size=s.hash_block_size,
                max_model_len=s.max_model_len, model="llama-8192", policy=str(s.policy),
                engine=type(core).__name__, scheduler=type(s).__name__, executor=type(device).__name__,
                queue=type(s.waiting).__name__, queue_module=type(s.waiting).__module__,
                **{("skipped_queue" if V030 else "kv_holding_queue"): type(secondary).__name__},
                adaptive_long_prefill_threshold=adaptive,
                local_prefill_interval=1, external_prefill_throttle=throttle,
                prefill_gate=type(core)._should_throttle_prefills.__qualname__,
                source=str(SOURCE), source_checks=PINS, python=sys.executable,
                pythonpath=os.environ["PYTHONPATH"], pid=os.getpid(),
                versions=dict(vllm=VERSION, torch=version("torch")),
                timing="external_integer_ns", forward=False)


class Engine:
    def __init__(self):
        self.llm = None
        self.cfg = None

    def close(self):
        if self.llm is not None:
            self.llm.engine_core.shutdown()
            self.llm = None

    def run(self, case, audit, *, fold=False, per_step=False):
        graph = validate(case)
        cfg = config_for(case["config"])
        if cfg["page_size"] not in (32, 64):
            raise NotImplementedError("release reference supports P32 or P64")
        spec = profile(case["clock"])
        start = perf_counter_ns()
        reuse = self.llm is not None and self.cfg == cfg
        if reuse:
            core = self.llm.engine_core.engine_core
            old = core.scheduler
            old.shutdown()
            core.scheduler = type(old)(
                vllm_config=core.vllm_config, kv_cache_config=old.kv_cache_config,
                structured_output_manager=core.structured_output_manager,
                include_finished_set=False, log_stats=False, block_size=cfg["page_size"],
                hash_block_size=cfg["page_size"])
        else:
            self.close()
            self.llm = _build(cfg)
            self.cfg = cfg.copy()
            core = self.llm.engine_core.engine_core
        runtime = _runtime(core, cfg)
        runtime.update(reused_engine=reuse, cold_scheduler=True, profile=spec,
                       init_ns=perf_counter_ns()-start)
        result = replay(self.llm, core, graph, spec, audit, fold=fold,
                        per_step=per_step, version=VERSION)
        if not V030 and core.scheduler.deferred_waiting:
            raise RuntimeError("release deferred requests not drained")
        result.update(backend="release-step" if per_step else "release-depth" if fold else "release",
                      version=VERSION, release_runtime=runtime,
                      effective_config=runtime["config"].copy(),
                      fallback="no eligible decode span" if fold and not result["spans"] else None,
                      local_prefill_interval=runtime["local_prefill_interval"])
        return result
