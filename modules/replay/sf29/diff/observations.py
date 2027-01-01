"""Optional case-aware checks on already-produced receipts. No scheduling."""
from hashlib import sha256
from json import dumps


def fingerprint(case):
    data = dumps(case, ensure_ascii=False, sort_keys=True, allow_nan=False,
                 separators=(',', ':')).encode('utf-8')
    return sha256(data).hexdigest()


def bind(case, data, rows):
    """Check supplied observations against the input, using this side's own finishes."""
    expected = {q['id']: q for q in case['requests']}
    if len(expected) != len(case['requests']):
        raise ValueError('duplicate id in supplied case')
    issues = []
    evidence = {}
    parents = {}
    for e in case.get('links', {}).get('edges', ()):
        parents.setdefault(e['child'], []).append((e['parent'], e['lag_ns']))
    for k in ('config', 'clock'):
        if k in data and data[k] != case[k]:
            issues.append(dict(field=k, reason='differs from supplied case'))
    for k in dict.fromkeys((*expected, *rows)):
        if k not in rows or k not in expected:
            issues.append(dict(id=k, field='id', reason='unknown' if k in rows else 'absent'))
            continue
        r = rows[k]
        actual = r.get('output_ids')
        if actual is not None and actual != expected[k]['output_ids']:
            i = next((j for j,(a,b) in enumerate(zip(actual,expected[k]['output_ids']))
                      if a != b), min(len(actual), len(expected[k]['output_ids'])))
            issues.append(dict(id=k, field='output_ids', index=i, reason='replay mismatch'))
        deps = parents.get(k, ())
        if deps:
            if any(p not in rows or rows[p].get('finish_ns') is None for p,_ in deps):
                issues.append(dict(id=k, field='arrival_ns', reason='unobserved parent finish'))
                continue
            bound = max(rows[p]['finish_ns']+lag for p,lag in deps)
            evidence[k] = dict(bound_ns=bound, controlling_parents=[
                p for p,lag in deps if rows[p]['finish_ns']+lag == bound])
        else:
            bound = expected[k]['arrival_ns']
        if r.get('arrival_ns') is not None and r['arrival_ns'] != bound:
            issues.append(dict(id=k, field='arrival_ns', expected=bound, actual=r['arrival_ns']))
    return issues, evidence


def explain(case, comparison, a, b):
    left, la = bind(case, comparison.left, a)
    right, rb = bind(case, comparison.right, b)
    comparison.coverage['case_checks'] = dict(left=left, right=right)
    for side, issues in (('left', left), ('right', right)):
        if issues:
            comparison.missing.append(f'{side}: failed case obligations')
    for change in comparison.changed:
        if change['field'] == 'arrival_ns' and change['id'] in la and change['id'] in rb:
            key = change['id']
            x,y = la[key],rb[key]
            change['parent_bounds'] = dict(left=x, right=y)
            if change['left'] == x['bound_ns'] and change['right'] == y['bound_ns']:
                change['category'] = 'propagated_parent_finish'
            else:
                change['category'] = 'release_rule_violation'
