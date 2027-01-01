"""Public input checks, dependency releases and source pins. No vLLM import."""
from graphlib import TopologicalSorter, CycleError
from hashlib import sha256
import json
from pathlib import Path

from .pricing import CLOCK, STEP, Clock, LIMIT_NS, profile

ROOT = Path(__file__).resolve().parent
COMMIT = 'a772dcc2fc59a838d5ec3f3f56b9588aa0929d98'
LEGACY_COMMIT = 'e14cdc393bf9ad6c9862d67b729945a012132954'
MANIFESTS = {COMMIT: 'pins.json', LEGACY_COMMIT: 'pins-e14cdc39.json'}
MODES = ('native', 'events_depth', 'quiet_depth')
CONFIG = dict(page_size=32, pages=2048, max_seqs=16, budget=2048, apc=True, full_isl=True)



def in_range(ns):
    if type(ns) is not int or ns < 0:
        raise ValueError('expected non-negative integer nanoseconds')
    if ns >= LIMIT_NS:
        raise NotImplementedError('virtual timestamps must be below 2^21 seconds')
    return ns


def fields(obj, required, optional=()):
    if not isinstance(obj, dict) or not set(required) <= obj.keys():
        raise ValueError(f'expected object with fields {sorted(required)}')
    extra = obj.keys() - set(required) - set(optional)
    if extra:
        raise NotImplementedError(f'unsupported fields: {sorted(extra)}')


def config_for(config):
    fields(config, CONFIG, ('policy', 'long_prefill_token_threshold', 'prefill_schedule_interval'))
    config = {'policy': 'fcfs', 'long_prefill_token_threshold': 0, 'prefill_schedule_interval': 1, **config}
    if config['policy'] not in ('fcfs', 'priority'):
        raise ValueError('policy must be fcfs or priority')
    threshold = config['long_prefill_token_threshold']
    if type(threshold) is not int or threshold < 0:
        raise ValueError('long_prefill_token_threshold must be a non-negative integer')
    for k in ('page_size', 'pages', 'max_seqs', 'budget', 'prefill_schedule_interval'):
        if type(config[k]) is not int or config[k] < 1:
            raise ValueError(f'{k} must be a positive integer')
    if any(type(config[k]) is not bool for k in ('apc', 'full_isl')):
        raise ValueError('apc and full_isl must be booleans')
    if max(config['page_size'], config['pages']) >= 2**31:
        raise NotImplementedError('page size and physical block IDs must fit vLLM int32 tables')
    if config['page_size'] % 32:
        raise NotImplementedError('pinned CPU simulation requires a multiple of 32 tokens per page')
    if config['max_seqs'] > config['budget']:
        raise NotImplementedError('vLLM requires budget >= max_seqs')
    if config['budget'] < 2:
        raise NotImplementedError('the pinned worker warms up with a two-token prompt')
    if threshold > context_for(config):
        raise ValueError('long_prefill_token_threshold exceeds max_model_len')
    return config


def context_for(config):
    return min(65536, config['page_size'] * config['pages'])


def check_price(spec, config):
    slots = config['max_seqs']
    if Clock(spec).device_ns(config['budget'], slots, slots * context_for(config)) >= LIMIT_NS:
        raise NotImplementedError('per-step charge exceeds the virtual clock precision domain')


class Flow:
    """Resolve each join only when all its parents have actually completed."""
    def __init__(self, rows, links):
        self.rows = rows
        index = {r['id']: i for i, r in enumerate(rows)}
        if len(index) != len(rows):
            raise ValueError('duplicate request id')
        self.parents = [{} for _ in rows]
        self.children = [[] for _ in rows]
        fields(links, ('edges',))
        if not isinstance(links['edges'], list):
            raise ValueError('links.edges must be a list')
        for e in links['edges']:
            fields(e, ('parent', 'child', 'lag_ns'))
            if any(type(e[k]) not in (str, int) or e[k] not in index for k in ('parent', 'child')):
                raise ValueError('unknown or invalid link endpoint')
            i, j = index[e['parent']], index[e['child']]
            if i in self.parents[j]:
                raise ValueError('duplicate edge')
            if rows[j]['arrival_ns']:
                raise ValueError('dependent arrival_ns must be zero')
            self.parents[j][i] = in_range(e['lag_ns'])
            self.children[i].append(j)
        try:
            TopologicalSorter(dict(enumerate(self.parents))).prepare()
        except CycleError as exc:
            raise ValueError('dependency cycle') from exc
        self.remaining = list(map(len, self.parents))

    def bound(self, j, end):
        if not self.parents[j]:
            return self.rows[j]['arrival_ns']
        return max(end[i] + lag for i, lag in self.parents[j].items())


def validate(case):
    fields(case, ('config', 'clock', 'requests'), ('name', 'model', 'links'))
    if case.get('model', 'llama-8192') != 'llama-8192':
        raise NotImplementedError('native model is llama-8192')
    config = config_for(case['config'])
    check_price(profile(case['clock']), config)
    limit = context_for(config)
    rows = case['requests']
    if not isinstance(rows, list) or not rows:
        raise ValueError('expected a non-empty request list')
    for r in rows:
        fields(r, ('id', 'arrival_ns', 'prompt_ids', 'output_ids'), ('priority',))
        priority = r.get('priority', 0)
        if type(priority) is not int or not -(2**31) <= priority < 2**31:
            raise ValueError('priority must be a signed 32-bit integer')
        if priority and config['policy'] != 'priority':
            raise ValueError('nonzero request priority requires policy=priority')
        if type(r['id']) not in (str, int):
            raise ValueError('request id must be an integer or string')
        in_range(r['arrival_ns'])
        for k in ('prompt_ids', 'output_ids'):
            ids = r[k]
            if not isinstance(ids, list) or not ids or any(type(x) is not int or not 0 <= x < 8192 for x in ids):
                raise ValueError(f'{k} must contain token ids in [0,8191]')
        if len(r['prompt_ids']) + len(r['output_ids']) > limit:
            raise NotImplementedError(f"request {r['id']!r} exceeds {limit}-token context including final output")
    return Flow(rows, case.get('links', {'edges': []}))


def identify_source(root):
    """Require one complete manifest. Never combine matches across revisions."""
    candidates = {rev: json.loads((ROOT / file).read_bytes()) for rev, file in MANIFESTS.items()}
    for name in candidates[COMMIT]:
        path = root / name
        digest = sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        candidates = {rev: pins for rev, pins in candidates.items() if pins[name] == digest}
        if not candidates:
            raise NotImplementedError(f'expected PR 61506 at {COMMIT} or {LEGACY_COMMIT}, source differs: {name}')
    (match,) = candidates.items()
    return match


def verify_source(root):
    return identify_source(root)[1]
