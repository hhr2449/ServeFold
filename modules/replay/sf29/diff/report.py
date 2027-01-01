"""Compare observations from the V29 contract without importing either engine."""
from itertools import zip_longest
from json import dumps

from .observations import explain, fingerprint
from ..api import effective_config, check_queue

LIGHT = ('arrival_ns', 'submitted_ns', 'output_ids', 'token_ns', 'first_ns',
         'finish_ns', 'hit_tokens')
AUDIT = ('admit_ns', 'admission_hits', 'preemptions', 'computed_tokens',
         'cumulative_hit_tokens')
SEQUENCES = ('output_ids', 'token_ns', 'admission_hits')
META = ('backend', 'version', 'audit')
PAGES = ('new_blocks', 'free_after_alloc', 'free_after_finish')
# End of the preceding grant precedes release and scheduling at the same ns.
ORDER = ('end_ns', 'free_after_finish', 'output_ids', 'token_ns', 'first_ns',
         'finish_ns', 'arrival_ns', 'submitted_ns', 'step', 'start_ns',
         'admit_ns', 'admission_hits', 'victims', 'withdrawals', 'grants', 'new_blocks', 'free_after_alloc', 'price_shape')
CAUSE = dict(arrival_ns='release', submitted_ns='submission',
             admission_hits='prefix_or_readmission', admit_ns='admission',
             grants='ordered_allocation', step='step_sequence', price_shape='pricing',
             start_ns='clock', end_ns='clock', output_ids='token_replay',
             token_ns='delivery', first_ns='delivery', finish_ns='completion',
             preemptions='preemption_count', hit_tokens='reported_cache',
             cumulative_hit_tokens='cumulative_cache', computed_tokens='work',
             new_blocks='block_allocation', free_after_alloc='capacity_after_allocation',
             free_after_finish='capacity_after_release', logical_steps='step_count',
             decision='selection', id='request_set', victims='preemption',
             withdrawals='same_schedule_retraction', queue_keys='queue_order',
             cadence='prefill_gate_state')
ABSENT = object()


def _encoded(x):
    return dumps(x, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _instant(*times):
    return min((t for t in times if t is not None), default=None)


def _order(event):
    t = event['at_ns']
    key = event['field']
    phase = ORDER.index(key) if key in ORDER else len(ORDER)
    if event.get('control_boundary'):
        phase = len(ORDER)
    return (t is None, t or 0, phase,
            event.get('step', 0), event.get('index', 0))


def _at(seq, i):
    return seq[i] if seq is not None and i < len(seq) else None


def _head(a, b):
    for i, (x, y) in enumerate(zip_longest(a, b, fillvalue=ABSENT)):
        if x != y:
            return i, x, y
    return None


def _metrics(rows, skip):
    out = {'requests': len(rows)}
    if not rows:
        return out
    for name, field in (('ttft', 'first_ns'), ('e2e', 'finish_ns')):
        if skip.intersection((field, 'arrival_ns')):
            continue
        if all(r.get(field) is not None and r.get('arrival_ns') is not None for r in rows):
            times = sorted(r[field]-r['arrival_ns'] for r in rows)
            out[name+'_ns'] = dict(total=sum(times), maximum=times[-1],
                                   p90=times[(9*len(times)-1)//10], p95=times[(95*len(times)-1)//100])
    if 'arrival_ns' not in skip and 'finish_ns' not in skip and 'e2e_ns' in out:
        out['workflow_ns'] = max(r['finish_ns'] for r in rows) - min(r['arrival_ns'] for r in rows)
    for field in ('hit_tokens', 'computed_tokens', 'preemptions', 'cumulative_hit_tokens'):
        if field not in skip and all(r.get(field) is not None for r in rows):
            out[field] = sum(r[field] for r in rows)
    return out


def _flips(metrics):
    """Integer intervals for one independent upper bound, with <= acceptance."""
    left, right = metrics['left'], metrics['right']
    out = []
    for key in ('ttft_ns', 'e2e_ns', 'workflow_ns'):
        if key not in left or key not in right:
            continue
        a, b = left[key], right[key]
        if key != 'workflow_ns':
            a, b = a['maximum'], b['maximum']
        if a != b:
            out.append(dict(field=key, inclusive_ns=min(a,b), exclusive_ns=max(a,b),
                            feasible_side='left' if a < b else 'right'))
    return out


def scheduler_target(result):
    """The scheduler being modelled, separate from the implementation build."""
    if "fast_runtime" in result:
        return result["fast_runtime"].get("target")
    if "native_runtime" in result:
        commit = result["native_runtime"].get("commit")
        return commit[:8] if commit else None
    if "release_runtime" in result or result.get("requested_backend", "").startswith("release"):
        return result["version"].removesuffix("+cpu") if "version" in result else None
    return None


def _metadata(result):
    data = {k: result[k] for k in (*META, 'case_sha256', 'config', 'profile',
                                   'clock', 'clock_rule', 'semantics', 'requested_backend', 'fallback',
                                   'receipt_format', 'servefold_version', 'binary_sha256') if k in result}
    data["scheduler_target"] = scheduler_target(result)
    return data


class _Comparison:
    def __init__(self, left, right, level):
        self.left = left
        self.right = right
        self.audit = level == 'audit'
        self.fields = LIGHT + AUDIT if self.audit else LIGHT
        self.changed = []
        self.missing = []
        self.skipped = set()
        self.ordered_victims = all(obj.get('semantics', {}).get('victims') == 'ordered'
                                   for obj in (left, right))
        self.problems = []
        self.coverage = {'level': level, 'fields': list(self.fields),
                         'step_pairs': 0, 'request_pairs': 0,
                         'physical_page_ids': 'not_observed'}
        self.identity = {'left': _metadata(left), 'right': _metadata(right)}
        targets = [self.identity[side]['scheduler_target'] for side in ('left', 'right')]
        self.identity['target_changed'] = targets[0] != targets[1] if None not in targets else None
        self.metrics = {}
        self.coverage['fallback'] = {}
        self.coverage['acceleration'] = {}
        for side, data in (('left', left), ('right', right)):
            info = data.get('acceleration', {})
            reason = data.get('fallback') or info.get('fallback')
            requested = data.get('requested_backend') or info.get('requested')
            effective = info.get('effective') or data.get('backend')
            if reason or (requested in ('page','depth','carry','hybrid','release-depth','release-step')
                          and effective in ('native','pr:native','release')):
                self.coverage['fallback'][side] = dict(
                    requested=requested, effective=effective,
                    reason=reason or 'requested acceleration ran native')
                self.missing.append(f'{side}.fallback: requested path was not executed')
            if info or requested in ('page','depth','carry','hybrid','release-depth','release-step') or reason:
                folded = data.get('counters', {}).get('covered_steps')
                state = ('fallback' if side in self.coverage['fallback'] else
                         'unknown' if folded is None else 'covered' if folded else 'zero_coverage')
                self.coverage['acceleration'][side] = dict(state=state, covered_steps=folded)

    def add(self, kind, field, x, y, time=None, **where):
        event = dict(kind=kind, field=field, at_ns=time, category=CAUSE[field], **where)
        for side, value in (('left', x), ('right', y)):
            if value is ABSENT:
                event[side] = None
                event['absent'] = side
            else:
                event[side] = value
        self.changed.append(event)

    def inputs(self, case_ids, require_identity, case):
        a, b = self.left, self.right
        pairs = []
        if case_ids is not None:
            if not isinstance(case_ids, (tuple, list)) or len(case_ids) != 2:
                raise ValueError('case_ids requires a pair of input digests')
            pairs.append(('case_ids', *case_ids))
            self.identity['case_ids'] = list(case_ids)
        if 'case_sha256' in a or 'case_sha256' in b:
            pairs.append(('case_sha256', a.get('case_sha256'), b.get('case_sha256')))
        self.identity['basis'] = 'caller_same_case'
        self.identity['version_changed'] = (a['version'] != b['version']
                                            if 'version' in a and 'version' in b else None)
        for name, x, y in pairs:
            if not x or not y:
                self.missing.append(name + ': incomplete identity')
            elif not isinstance(x, str) or not isinstance(y, str):
                self.problems.append(name + ': expected digest strings')
            elif x != y:
                self.problems.append(name + ': different inputs')
            else:
                self.identity['basis'] = name
        if len(pairs) == 2:
            for explicit, embedded in zip(case_ids, pairs[1][1:]):
                if embedded and explicit and embedded != explicit:
                    self.problems.append('explicit case_ids contradict receipt')
        if case is not None:
            expected = fingerprint(case)
            self.identity['expected_sha256'] = expected
            for name, x, y in pairs:
                if any(key and key != expected for key in (x,y)):
                    self.problems.append(name + ': not the supplied case')
            if self.identity['basis'] == 'caller_same_case':
                self.identity['basis'] = 'supplied_case_unstamped'
        if require_identity and self.identity['basis'] not in ('case_ids', 'case_sha256'):
            self.problems.append('need both input digests for stored comparisons')
        local = [r.get('local_prefill_interval') for r in (a, b)]
        self.identity['local_prefill_interval'] = local
        self.identity['same_local_cadence'] = local[0] == local[1] if None not in local else None
        for key in ('config', 'effective_config', 'clock', 'profile'):
            if key in a and key in b and _encoded(a[key]) != _encoded(b[key]):
                self.problems.append(key + ': different execution contracts')
        for side, obj in (('left', a), ('right', b)):
            if obj.get('receipt_format') == 'sf29/v2':
                for f in ('config', 'effective_config', 'clock', 'local_prefill_interval'):
                    if f not in obj:
                        self.missing.append(f'{side}: missing {f}')
            if 'effective_config' in obj:
                declared = obj.get('config', obj['effective_config'])
                if obj['effective_config'] != effective_config(declared):
                    self.problems.append(f'{side}: effective config differs from declared config')
                if case is not None and obj['effective_config'] != effective_config(case['config']):
                    self.problems.append(f'{side}: effective config differs from input')
            runtime = obj.get('native_runtime') or obj.get('release_runtime') or obj.get('fast_runtime', {})
            for name in ('config', 'profile'):
                if name not in runtime or name not in obj:
                    continue
                resolved = effective_config if name == 'config' else _encoded
                if resolved(runtime[name]) != resolved(obj[name]):
                    self.problems.append(f'{side}: effective {name} differs from declared {name}')
        sema, semb = a.get('semantics', {}), b.get('semantics', {})
        optional = ('grants', *PAGES, 'price_shape', 'victims') if self.audit else ()
        for field in (*self.fields, 'logical_steps', *optional):
            if field in sema and field in semb and sema[field] != semb[field]:
                self.skipped.add(field)
                self.missing.append(field + ': incompatible semantics')
            elif (field in sema) != (field in semb):
                if field != 'victims':
                    self.skipped.add(field)
                self.missing.append(field + ': unilateral semantics')
        self.coverage['excluded'] = sorted(self.skipped)

    def index(self, side, data):
        for key in META:
            if key not in data or data[key] is None:
                self.missing.append(f'{side}.{key}')
        if 'audit' in data and type(data['audit']) is not bool:
            self.problems.append(f'{side}.audit must be boolean')
        if self.audit and data.get('audit') is False:
            self.missing.append(f'{side}.audit=false')
        if not data.get('rows'):
            self.problems.append(f'{side}.rows: no requests to align')
            return {}
        rows = {}
        for i, r in enumerate(data['rows']):
            key = r.get('id')
            if type(key) not in (str, int) or key in rows:
                self.problems.append(f'{side}.rows[{i}]: invalid or duplicate id')
                continue
            rows[key] = r
            prefix = f'{side}.rows[{key!r}]'
            for f in self.fields:
                if f not in r or r[f] is None:
                    self.missing.append(f'{prefix}.{f}')
                elif f in SEQUENCES:
                    if not r[f]:
                        self.missing.append(f'{prefix}.{f}: empty')
                    elif f == 'admission_hits':
                        if any(len(v) != 2 or any(type(n) is not int or n < 0 for n in v)
                               for v in r[f]):
                            self.problems.append(f'{prefix}.{f}: invalid event')
                    elif any(type(n) is not int or n < 0 for n in r[f]):
                        self.problems.append(f'{prefix}.{f}: invalid sequence')
                elif type(r[f]) is not int or r[f] < 0:
                    self.problems.append(f'{prefix}.{f}: expected nonnegative integer')
            times = r.get('token_ns')
            if times and not self.problems:
                if (r.get('first_ns', times[0]) != times[0]
                        or r.get('finish_ns', times[-1]) != times[-1]
                        or any(t > u for t,u in zip(times,times[1:]))):
                    self.missing.append(prefix + ': inconsistent token times')
            if self.audit and r.get('admission_hits') and not self.problems:
                hits = r['admission_hits']
                if (r.get('admit_ns', hits[0][0]) != hits[0][0]
                        or r.get('preemptions', len(hits)-1) != len(hits)-1
                        or r.get('cumulative_hit_tokens', sum(v[1] for v in hits)) != sum(v[1] for v in hits)):
                    self.missing.append(prefix + ': inconsistent admission history')
            if r.get('token_ns') and r.get('output_ids') and len(r['token_ns']) != len(r['output_ids']):
                self.missing.append(prefix + ': unequal token/time counts')
        return rows

    def row(self, key, a, b):
        for f in self.fields:
            if f in self.skipped or a.get(f) is None or b.get(f) is None:
                continue
            x, y = a[f], b[f]
            if f not in SEQUENCES:
                if x != y:
                    t = _instant(x, y) if f.endswith('_ns') else None
                    self.add('request', f, x, y, t, id=key)
                continue
            first = _head(x, y)
            if first is None:
                continue
            i, u, v = first
            if f == 'admission_hits':
                t = _instant(*(z[0] for z in (u, v) if z is not ABSENT))
            else:
                t = _instant(*(_at(r.get('token_ns'), i) for r in (a, b)))
            self.add('admission' if f == 'admission_hits' else 'token',
                     f, u, v, t, id=key, index=i, lengths=[len(x), len(y)])

    def steps(self):
        streams = []
        for side, data in (('left', self.left), ('right', self.right)):
            seq = data.get('steps')
            if not seq:
                self.missing.append(side + '.steps')
            streams.append(seq)
            if not seq:
                continue
            if len(seq) != data.get('counters', {}).get('logical_steps', len(seq)):
                self.missing.append(side + '.steps: logical_steps mismatch')
            allocated = {r['id']: 0 for r in data['rows']}
            last_end = 0
            for i, step in enumerate(seq, 1):
                for f in ('step', 'start_ns', 'end_ns', 'grants'):
                    if step.get(f) is None:
                        self.missing.append(f'{side}.steps[{i}].{f}')
                for f in ('step', 'start_ns', 'end_ns'):
                    if step.get(f) is not None and (type(step[f]) is not int or step[f] < 0):
                        self.problems.append(f'{side}.steps[{i}].{f}: invalid integer')
                        return
                # A priority victim can be the first running request. Removing it
                # changes the queue even if this schedule makes no model grant.
                control = (step.get('grants') == [] and bool(step.get('victims'))
                           and data.get('effective_config', data.get('config', {})).get('policy') == 'priority')
                if step.get('start_ns') is not None and step.get('end_ns') is not None:
                    if (step['start_ns'] < last_end or step['end_ns'] < step['start_ns'] or
                            (step['end_ns'] == step['start_ns']) != control or
                            (control and step.get('price_shape', [0,0,0]) != [0,0,0])):
                        self.missing.append(f'{side}.steps[{i}]: inconsistent interval')
                    last_end = step['end_ns']
                if step.get('victims') is not None:
                    victims = step['victims']
                    if (any(type(v) not in (int,str) or v not in allocated for v in victims)
                            or len(set(victims)) != len(victims)):
                        self.missing.append(f'{side}.steps[{i}]: invalid victim list')
                if step.get('grants') is not None:
                    ids = set()
                    for pair in step['grants']:
                        if (not isinstance(pair, (tuple,list)) or len(pair) != 2
                                or type(pair[0]) not in (int,str) or pair[0] in ids
                                or type(pair[1]) is not int or pair[1] <= 0):
                            self.problems.append(f'{side}.steps[{i}]: invalid or duplicate grant')
                            return
                        if pair[0] not in allocated:
                            self.missing.append(f'{side}.steps[{i}]: grant without request row')
                        else:
                            allocated[pair[0]] += pair[1]
                        ids.add(pair[0])
                    if not ids and not control:
                        self.missing.append(f'{side}.steps[{i}]: empty grants')
                if step.get('step') != i:
                    self.missing.append(f'{side}.steps[{i}]: expected one-based consecutive step')
            for r in data['rows']:
                if ('computed_tokens' not in self.skipped and r.get('computed_tokens') is not None
                        and allocated[r['id']] != r['computed_tokens']):
                    self.missing.append(f"{side}.rows[{r['id']!r}]: grants != computed_tokens")
        if not all(streams):
            return
        self.coverage['step_pairs'] = min(map(len, streams))
        seen = set()
        pages = self.coverage['page_events'] = {}
        for f in PAGES:
            counts = [sum(s.get(f) is not None for s in seq) for seq in streams]
            pages[f] = dict(left=counts[0], right=counts[1], paired=0)
            if any(counts) or any(r.get('receipt_format') == 'sf29/v2' for r in (self.left, self.right)):
                for side, seq, n in zip(('left','right'), streams, counts):
                    if n != len(seq):
                        self.missing.append(f'{side}.steps.{f}: {n}/{len(seq)}')
            if f == 'new_blocks':
                for side, data, seq, n in zip(('left','right'), (self.left,self.right), streams, counts):
                    total = data.get('counters', {}).get(f)
                    if n == len(seq) and total is not None and sum(s[f] for s in seq) != total:
                        self.missing.append(f'{side}.steps.new_blocks: does not sum to counter')
        for name in ('victims','price_shape'):
            counts = [sum(s.get(name) is not None for s in seq) for seq in streams]
            self.coverage[name] = dict(left=counts[0], right=counts[1], paired=0)
            for side, obj, seq, n in zip(('left','right'), (self.left,self.right), streams, counts):
                declared = (name == 'victims' and 'victims' in obj.get('semantics', {}))
                linear = name == 'price_shape' and obj.get('profile', {}).get('kind') == 'linear'
                if (any(counts) or declared or linear) and n != len(seq):
                    self.missing.append(f'{side}.steps.{name}: {n}/{len(seq)}')
        for i, (a, b) in enumerate(zip_longest(*streams), 1):
            if a is None or b is None:
                self.add('step', 'step', i if a else ABSENT, i if b else ABSENT,
                         (a or b).get('start_ns'), step=i, lengths=list(map(len, streams)))
                break
            start = _instant(a.get('start_ns'), b.get('start_ns'))
            if a.get('price_shape') is not None and b.get('price_shape') is not None:
                self.coverage['price_shape']['paired'] += 1
            if ('victims' not in self.skipped and a.get('victims') is not None
                    and b.get('victims') is not None):
                self.coverage['victims']['paired'] += 1
                ordered = self.ordered_victims
                diff = (a['victims'] != b['victims'] if ordered
                        else set(a['victims']) != set(b['victims']))
                if 'victims' not in seen and diff:
                    self.add('resource', 'victims', a['victims'], b['victims'], start, step=i)
                    seen.add('victims')
            for f in PAGES:
                if f in self.skipped or a.get(f) is None or b.get(f) is None:
                    continue
                pages[f]['paired'] += 1
                if f not in seen and a[f] != b[f]:
                    when = (_instant(a.get('end_ns'), b.get('end_ns'))
                            if f == 'free_after_finish' else start)
                    self.add('resource', f, a[f], b[f], when, step=i,
                             control_boundary=f == 'free_after_finish' and when == start)
                    seen.add(f)
            for f in ('step', 'start_ns', 'grants', 'price_shape', 'end_ns'):
                if f in seen or f in self.skipped or a.get(f) is None or b.get(f) is None:
                    continue
                x, y = a[f], b[f]
                if x == y:
                    continue
                seen.add(f)
                if f == 'grants':
                    j, u, v = _head(x, y)
                    self.add('grant', f, u, v, start, step=i, index=j, lengths=[len(x), len(y)])
                else:
                    t = _instant(a.get('end_ns'), b.get('end_ns')) if f == 'end_ns' else start
                    self.add('step', f, x, y, t, step=i,
                             control_boundary=f == 'end_ns' and t == start)

    def ledger(self, field):
        x, y = self.left.get(field), self.right.get(field)
        if x is None or y is None:
            if any(field in r or r.get('receipt_format') == 'sf29/v2'
                   for r in (self.left, self.right)):
                self.missing.append(field + ': incomplete event ledger')
            return
        diff = _head(x, y)
        self.coverage[field] = [len(x), len(y)]
        if diff:
            i, a, b = diff
            if field == 'withdrawals':
                step = min(w['step'] for w in (a, b) if w is not ABSENT)
                when = _instant(*(r['steps'][step-1]['start_ns'] for r in (self.left, self.right)
                                  if 1 <= step <= len(r['steps'])))
                self.add('resource', field, a, b, when, step=step, index=i)
            else:
                self.add('queue', field, a, b, index=i)

    def cadence(self):
        # Gate state is meaningful only for two schedulers applying the
        # same local hold. Older engines accept the setting but omit the gate.
        gap = self.left.get('local_prefill_interval', 1)
        if gap <= 1 or self.right.get('local_prefill_interval') != gap:
            return
        x, y = self.left.get('cadence'), self.right.get('cadence')
        if x is None or y is None:
            self.missing.append('cadence: missing state while the local gate is active')
            return
        for field in ('start', 'after_preemption', 'end'):
            if field not in x or field not in y:
                self.missing.append('cadence.' + field + ': missing state')
                continue
            if x[field] == y[field]:
                continue
            if field == 'after_preemption':
                i, a, b = _head(x[field], y[field])
                step = min(r['step'] for r in (a, b) if r is not ABSENT)
                self.add('resource', 'cadence', a, b, step=step, phase=field, index=i)
            else:
                self.add('resource', 'cadence', x[field], y[field], phase=field)
            break

    def counts(self):
        a, b = (r.get('counters', {}) for r in (self.left, self.right))
        self.coverage['counters'] = {'left': a, 'right': b}
        self.coverage['resource_events'] = {
            'comparison': 'diagnostic_only',
            'left': len(self.left['resource_events']) if 'resource_events' in self.left else None,
            'right': len(self.right['resource_events']) if 'resource_events' in self.right else None,
        }
        for field in ('logical_steps', 'schedule_calls'):
            for side, group in (('left', a), ('right', b)):
                if group.get(field) is None:
                    self.missing.append(f'{side}.counters.{field}')
                elif type(group[field]) is not int or group[field] < int(field == 'logical_steps'):
                    self.problems.append(f'{side}.counters.{field}: invalid count')
        for f in (('logical_steps','new_blocks') if self.audit else ('logical_steps',)):
            if f in self.skipped:
                continue
            if a.get(f) is not None and b.get(f) is not None:
                if a[f] != b[f]:
                    self.add('aggregate', f, a[f], b[f])
            elif f == 'new_blocks' and (f in a or f in b):
                self.missing.append('counters.new_blocks: incomplete')
        self.coverage['allocated_block_count'] = self.audit and 'new_blocks' not in self.skipped and all(
            c.get('new_blocks') is not None for c in (a,b))

    def finish(self):
        if self.problems:
            status = 'incomparable'
        elif self.changed:
            status = 'different'
        else:
            status = 'partial' if self.missing else 'equal'
        victims = self.coverage.get('victims')
        if victims:
            victims['complete'] = victims['paired'] == self.coverage['step_pairs'] == max(
                len(self.left['steps']), len(self.right['steps']))
            victims['comparison'] = ('unavailable' if not victims['paired'] else
                                     'ordered' if self.ordered_victims else 'set')
        self.coverage['same_audit_level'] = self.left.get('audit') == self.right.get('audit')
        self.changed.sort(key=_order)
        by_kind = {}
        for change in self.changed:
            by_kind.setdefault(change['kind'], change)
        first = self.changed[0] if self.changed else None
        return dict(status=status, first=first, missing=self.missing, changed=self.changed,
                    identity=self.identity, coverage=self.coverage, metrics=self.metrics,
                    problems=self.problems, first_by_kind=by_kind)


def compare(left, right, *, case_ids=None, decisions=None, level='audit', require_identity=False, case=None):
    """Report earliest observed differences. No invocation of either backend."""
    if level not in ('audit', 'light'):
        raise ValueError("level must be 'audit' or 'light'")
    c = _Comparison(left, right, level)
    c.inputs(case_ids, require_identity, case)
    if c.problems:
        return c.finish()
    a = c.index('left', left)
    b = c.index('right', right)
    if c.problems:
        return c.finish()
    for k in dict.fromkeys((*a, *b)):
        if k not in a or k not in b:
            c.add('request', 'id', k if k in a else ABSENT, k if k in b else ABSENT, id=k)
        else:
            c.row(k, a[k], b[k])
            c.coverage['request_pairs'] += 1
    if case is not None:
        explain(case, c, a, b)
        for side, obj, rows in (('left', left, a), ('right', right, b)):
            if ('queue_keys' in obj and rows.keys() == {r['id'] for r in case['requests']}
                    and all(r.get('arrival_ns') is not None for r in rows.values())
                    and not check_queue(case, obj)):
                c.problems.append(f'{side}: unexpected enqueue order or priority')
    c.ledger('queue_keys')
    if c.audit:
        c.steps()
        c.ledger('withdrawals')
        c.cadence()
    c.counts()
    excluded = c.skipped if c.audit else c.skipped.union(AUDIT)
    c.metrics = {'left': _metrics(a.values(), excluded),
                 'right': _metrics(b.values(), excluded)}
    if a.keys() == b.keys():
        c.metrics['deadline_flips'] = _flips(c.metrics)
    if decisions is not None:
        if not isinstance(decisions, (tuple, list)) or len(decisions) != 2:
            raise ValueError('decisions must be a pair')
        x, y = decisions
        different = _encoded(x) != _encoded(y)
        c.metrics['decision'] = dict(left=x, right=y, changed=different)
        if different:
            c.add('decision', 'decision', x, y)
    return c.finish()
