"""Bounded discrepancy reduction. Backends are supplied by the caller."""
from copy import deepcopy
from .observations import fingerprint as _digest
from .report import compare


def _size(case):
    rows = case['requests']
    return dict(requests=len(rows), tokens=sum(len(r['prompt_ids']) + len(r['output_ids'])
                                               for r in rows))


def _signature(diff):
    first = diff['first']
    owners = []
    if 'id' in first:
        owners.append(first['id'])
    if first['kind'] == 'grant':
        owners.extend(first[side][0] if first[side] is not None else None
                      for side in ('left', 'right'))
    if first['field'] == 'victims':
        owners.extend(dict.fromkeys(first['left'] + first['right']))
    # Preserve implicated requests, disagreement direction and any decision flip.
    x, y = first['left'], first['right']
    if first['kind'] == 'grant' and x is not None and y is not None:
        x, y = x[1], y[1]
    sign = (x > y) - (x < y) if type(x) is type(y) is int else None
    engines = [{k: diff['identity'][side].get(k) for k in ('backend', 'version')}
               for side in ('left', 'right')]
    decision = diff['metrics'].get('decision')
    return dict(kind=first['kind'], field=first['field'], category=first['category'], owners=owners,
                absent=first.get('absent'), sign=sign, engines=engines,
                fallback=diff['coverage']['fallback'],
                decision=decision if decision and decision['changed'] else None)


def _without(case, remove, keep):
    # Deleting a parent deletes all descendants. Never turn a child into a root.
    edges = case.get('links', {}).get('edges', [])
    children = {}
    for edge in edges:
        children.setdefault(edge['parent'], []).append(edge['child'])
    queue = list(remove)
    while queue:
        for child in children.get(queue.pop(), ()):
            if child not in remove:
                remove.add(child)
                queue.append(child)
    if remove & keep or len(remove) == len(case['requests']):
        return None
    probe = dict(case, requests=[r for r in case['requests'] if r['id'] not in remove])
    if 'links' in case:
        probe['links'] = dict(case['links'], edges=[e for e in edges if e['child'] not in remove])
    return probe


def _request_probes(case, keep):
    ids = [r['id'] for r in case['requests'] if r['id'] not in keep]
    width = len(ids)
    while width:
        for start in range(0, len(ids), width):
            remove = set(ids[start:start+width])
            probe = _without(case, remove, keep)
            if probe is not None:
                yield probe, dict(op='drop', ids=[r['id'] for r in case['requests'] if r['id'] in remove])
        if width == 1:
            break
        width = (width+1)//2


def _token_probes(case, tried):
    # An edit can become viable after another change. Try fresh targets first
    # so one unchanged long prefix cannot consume every trial on each restart.
    for retry in (False, True):
        for part in ('output_ids', 'prompt_ids'):
            for i, r in enumerate(case['requests']):
                n = len(r[part])
                if n < 2:
                    continue
                for size in dict.fromkeys((1, n//2, n-1)):
                    move = (r['id'], part, size)
                    if (move in tried) != retry:
                        continue
                    tried.add(move)
                    rows = case['requests'].copy()
                    rows[i] = dict(r, **{part: r[part][:size]})
                    yield dict(case, requests=rows), dict(op='truncate', id=r['id'], field=part, length=size)


def _report(pair, level, digest, case):
    a, b, *rest = pair
    if len(rest) > 1:
        raise ValueError('expected two receipts and optionally a decision pair')
    for obj in (a, b):
        if obj.get('case_sha256', digest) != digest:
            raise ValueError('receipt does not belong to this replay input')
    return compare(a, b, decisions=rest[0] if rest else None, level=level, case=case)


def reduce_case(case, replay, *, max_trials=32, level='audit', baseline=None):
    """Each trial is one replay pair, including the original unless supplied.

    A baseline must have the same format as replay(candidate). Only known
    unsupported candidates are skipped. Engine failures are not witnesses.
    """
    if type(max_trials) is not int or max_trials < 1:
        raise ValueError('max_trials must be a positive integer')
    current = deepcopy(case)
    original = _digest(current)
    trials = 0
    if baseline is None:
        baseline = replay(deepcopy(current))
        trials += 1
    diff = _report(baseline, level, original, current)
    if diff['status'] != 'different':
        raise ValueError('reduction needs comparable receipts with an observed difference')
    signature = _signature(diff)
    keep = set(signature['owners'])
    parents = {}
    for edge in case.get('links', {}).get('edges', []):
        parents.setdefault(edge['child'], []).append(edge['parent'])
    queue = list(keep)
    while queue:
        for parent in parents.get(queue.pop(), ()):
            if parent not in keep:
                keep.add(parent)
                queue.append(parent)
    seen = {original}
    tried = set()
    history = []
    before = _size(current)
    original_first = diff['first']
    while trials < max_trials:
        accepted = False
        for probes in (_request_probes(current, keep), _token_probes(current, tried)):
            for probe, edit in probes:
                fingerprint = _digest(probe)
                if fingerprint in seen:
                    continue
                seen.add(fingerprint)
                trials += 1
                record = dict(trial=trials, edit=edit, case_sha256=fingerprint, accepted=False)
                history.append(record)
                try:
                    pair = replay(deepcopy(probe))
                except NotImplementedError as exc:
                    record.update(status='unsupported', reason=str(exc))
                else:
                    result = _report(pair, level, fingerprint, probe)
                    record.update(status=result['status'], first=result['first'])
                    if result['status'] == 'different' and _signature(result) == signature:
                        current, diff = probe, result
                        record['accepted'] = accepted = True
                if accepted or trials == max_trials:
                    break
            if accepted or trials == max_trials:
                break
        if not accepted:
            break
    return dict(case=current, case_sha256=_digest(current), original_sha256=original,
                diff=diff, trials=trials, history=history, signature=signature,
                original_first=original_first, before=before, after=_size(current),
                budget_reached=trials == max_trials)
