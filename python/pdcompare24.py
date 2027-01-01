"""Audit a native live24 directory against a completed AISim PD Replay receipt."""
import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path


def need(condition, message):
    if not condition:
        raise ValueError(message)


def records(root, name, key):
    with (root / (name + '.csv')).open(encoding='utf-8', newline='') as f:
        rows = list(csv.DictReader(f))
    table = {int(r[key]): r for r in rows}
    need(len(table) == len(rows), 'duplicate ' + name + ' key')
    return table


def prefill_work(root, identities, compact):
    if compact:
        table = records(root, 'prefill', 'dispatch_id')
        counters = records(root, 'work', 'id')
        need(table.keys() == counters.keys() == identities.keys(), 'incomplete compact P counters')
        work = {}
        for j, row in table.items():
            tokens = int(row['computed_tokens'])
            need(tokens == int(counters[j]['p_tokens']) and row['row'] == identities[j]['id']
                 and row['attempt'] == identities[j]['attempt'], 'compact P identity or work mismatch')
            work[j] = dict(p_reuse=16*(int(row['reused_pages'])+int(row['batch_pages'])), p_work=tokens)
        return work
    work = {}
    with (root / 'grants.csv').open(encoding='utf-8', newline='') as f:
        for grant in csv.DictReader(f):
            if grant['stage'] != '0':
                continue
            j = int(grant['id'])
            past = int(grant['past'])
            entry = work.setdefault(j, dict(p_reuse=past, p_work=0))
            need(past == entry['p_reuse'] + entry['p_work'], 'inconsistent P grants')
            entry['p_work'] += int(grant['tokens'])
    return work


def servefold(root, users, compact=False):
    identities = records(root, 'identity', 'dispatch_id')
    dispatch = records(root, 'dispatch', 'dispatch_id')
    physical = records(root, 'requests', 'id')
    logical = records(root, 'logical', 'row')
    leases = records(root, 'source', 'id') if (root / 'source.csv').exists() else {}
    reservations = records(root, 'reservations', 'id')
    work = prefill_work(root, identities, compact)
    need(identities.keys() == dispatch.keys() == physical.keys() == logical.keys() == set(range(len(users))),
         'need one complete dispatch per logical request')
    out = {}
    for j in identities:
        identity, a, x = identities[j], dispatch[j], physical[j]
        idx = int(identity['id'])
        u, y = users[idx], logical[idx]
        name = u['id']
        need(identity['id'] == a['id'] and identity['attempt'] == a['attempt'] == y['attempt'] == '0'
             and int(y['dispatch_id']) == j and y['id'] == name and y['result'] == 'success'
             and a['arrival_ns'] == x['arrival_ns'] == y['arrival_ns']
             and x['first_ns'] == y['first_ns'] and x['finish_ns'] == y['end_ns']
             and int(a['prompt']) == u['p'] and int(x['output']) == u['d']
             and a['actual_p'] == x['p'] == y['p'] and x['d'] == y['d'], 'dispatch mismatch ' + name)
        out[name] = dict(dispatch_id=j, p=int(x['p']), d=int(x['d']), arrival=int(x['arrival_ns']),
                         admit=int(x['admit_ns']), reserve=int(x['reserve_ns']), ready=int(x['ready_ns']),
                         decode=int(x['decode_ns']), first=int(x['first_ns']), finish=int(x['finish_ns']),
                         pd_pages=int(reservations[j]['pd_pages']) if j in reservations else 0, **work[j])
        need(work[j]['p_work'] + work[j]['p_reuse'] == u['p'], 'P work mismatch ' + name)
        if leases:
            l = leases[j]
            need(l['p'] == x['p'] and l['d'] == x['d'] and l['admit_ns'] == x['admit_ns'],
                 'source lease mismatch ' + name)
            out[name].update(source_released=int(l['unlock_ns']), selected=int(l['select_ns']))
    return out


def requests_view(root, users):
    """Project the attempts ledger without fabricating rows for absent or failed launches."""
    attempts = records(root, 'attempts', 'dispatch_id')
    logical = records(root, 'logical', 'row')
    need(len(attempts) == len(users) and logical.keys() == set(range(len(users))),
         'need one successful attempt per logical request')
    out = {}
    for j, row in attempts.items():
        i = int(row['id'])
        u, y = users[i], logical[i]
        name = u['id']
        need(name == y['id'] and name not in out and y['result'] == 'success'
             and y['attempt'] == row['attempt'] == '0' and int(y['dispatch_id']) == j
             and all(row[k] == y[k] for k in ('arrival_ns', 'first_ns', 'p', 'd'))
             and row['finish_ns'] == y['end_ns'] and int(row['output']) == u['d'],
             'attempt or terminal mismatch ' + name)
        work = int(row['p_tokens'])
        hit = 16 * (int(row['reused_pages']) + int(row['batch_pages']))
        need(work + hit == u['p'], 'P work mismatch ' + name)
        out[name] = dict(dispatch_id=j, prompt=u['p'], output=int(row['output']),
                         p=int(row['p']), d=int(row['d']), arrival=int(row['arrival_ns']),
                         admit=int(row['admit_ns']), p_reuse=hit, p_work=work,
                         p_end=int(row['p_end_ns']), selected=int(row['select_ns']),
                         reserve=int(row['reserve_ns']), ready=int(row['ready_ns']),
                         decode=int(row['decode_ns']), source_released=int(row['unlock_ns']),
                         first=int(row['first_ns']), finish=int(row['finish_ns']),
                         pd_pages=int(row['pd_pages']))
    return out


def aisim(path, users):
    with (gzip.open if path.suffix == '.gz' else open)(path, 'rb') as f:
        raw = json.load(f)
    return replay_view(raw, users)


def replay_view(raw, users=None, *, play=None):
    size = len(users) if users is not None else raw['num_requests']
    need(len(raw['per_request']) == raw['completed_requests'] == size, 'incomplete AISim receipt')
    source = {u['id']: u for u in users} if users is not None else None
    if play is not None:
        outcome, = raw['agentic_play_outcomes']
        need(outcome['play_id'].endswith(':play:' + play) and outcome['status'] == 'completed',
             'different or incomplete AgentX play')
        prefix = outcome['play_id'].rsplit(':play:', 1)[0] + ':request:'
    out = {}
    for r in raw['per_request']:
        if play is not None:
            agent = r['agentic']
            need(agent['play_id'] == outcome['play_id'] and agent['request_id'].startswith(prefix),
                 'AgentX request from another play')
            name = agent['request_id'][len(prefix):]
        elif 'agentic' in r:
            name = r['agentic']['request_id'].split(':request:')[-1]
        else:
            need(not any(u.get('parents') for u in users), 'expected original agentic IDs for a tree')
            i = int(r['session_id'].removeprefix('request_')) - 1
            need(0 <= i < len(users), 'unknown trace row')
            name = users[i]['id']
        need(name not in out and (source is None or name in source), 'unknown or repeated AISim identity ' + name)
        if source is not None:
            need(r['input_length'] == source[name]['p'] and r['output_length'] == source[name]['d'],
                 'input or output length mismatch ' + name)
        need(r['terminal_status'] == 'completed' and r['readmission_count'] == 0, 'work mismatch ' + name)
        def ns(k):
            return -1 if r[k] is None else round(r[k]*1e6)
        out[name] = dict(session=r['session_id'], p=r['prefill_worker_idx'], d=r['decode_worker_idx'],
                         prompt=r['input_length'], output=r['output_length'],
                         arrival=ns('arrival_time_ms'), admit=ns('prefill_admit_ms'),
                         reserve=ns('destination_reserved_ms'), ready=ns('destination_activated_ms'),
                         decode=ns('decode_admit_ms'), first=ns('first_token_ms'), finish=ns('terminal_time_ms'),
                         source_held=ns('source_held_ms'), source_released=ns('source_released_ms'),
                         p_reuse=sum(h['reused_input_tokens'] for h in r['admission_history'] if h['pool']=='prefill'))
        out[name]['p_work'] = r['input_length'] - out[name]['p_reuse']
    return out


def assess(c, rows):
    ends, misses = {}, []
    slo = c.get('slo')
    for u in c['requests']:
        name = u['id']
        x = rows[name]
        gate = u.get('floor_ns', 0)
        for edge in u.get('parents', []):
            gate = max(gate, ends[edge['id']] + edge.get('lag_ns', 0))
        if gate != x['arrival']:
            misses.append(dict(id=name, expected=gate, actual=x['arrival']))
        ends[name] = x['finish']
        x['ttft'] = x['first'] - x['arrival']
        x['e2e'] = x['finish'] - x['arrival']
        x['passed'] = (x['ttft'] <= slo['ttft_ns'] and x['e2e'] <= slo['e2e_ns']) if slo else None
    return dict(count=len(rows), gate_misses=misses, drain_ns=max(ends.values()),
                passed=sum(x['passed'] for x in rows.values()) if slo else None)


def earliest_event(sf, ai):
    """Earliest differing observed clock, independent of input and dispatch order."""
    clocks = ('arrival','admit','reserve','ready','decode','source_released','first','finish')
    candidates = []
    for name, local in sf.items():
        for rank, key in enumerate(clocks):
            if key not in local or local[key] == ai[name][key]:
                continue
            times = (local[key], ai[name][key])
            candidates.append((min(t for t in times if t >= 0), rank, name, times))
    if candidates:
        at, rank, name, times = min(candidates)
        return dict(at_ns=at, id=name, field=clocks[rank], sf=times[0], aisim=times[1])


def compare(root, external):
    summary = json.loads((root / 'summary.json').read_bytes())
    cfg = (root / 'config.json').read_bytes()
    need(summary['config_sha256'] == hashlib.sha256(cfg).hexdigest(), 'config digest mismatch')
    c = json.loads(cfg)
    users = c['requests']
    for u in users:
        need(not u.keys() - {'id','p','d','keys','floor_ns','parents','decoder'}, 'unsupported action ' + u['id'])
    mode = c.get('observability', 'full')
    sf = requests_view(root, users) if mode == 'requests' else servefold(root, users, mode == 'compact')
    ai = aisim(external, users)
    for name in sf:
        sf[name]['pd_bytes'] = sf[name]['pd_pages'] * c['wire']['page_bytes']
        for x in (sf[name], ai[name]):
            if x['reserve'] >= 0 and x['ready'] >= 0:
                x['reserve_to_ready'] = x['ready'] - x['reserve']
    a, b = assess(c, sf), assess(c, ai)
    need(not a['gate_misses'] and a['drain_ns'] == summary['drain_ns']
         and a['passed'] == summary['passed'], 'ServeFold summary or parent gate mismatch')
    pair = {}
    for u in users:
        i = u['id']
        pair[i] = dict(sf=sf[i], aisim=ai[i])
    # A non-zero gate residual is evidence of a different release rule, not a corrected timestamp.
    fields = ['arrival','p','admit','p_reuse','p_work','reserve','d','ready','decode','first','finish','ttft','e2e','passed']
    if 'source_released' in sf[users[0]['id']]:
        fields.append('source_released')
    changes = {key: [i for i in pair if sf[i][key] != ai[i][key]] for key in fields}
    order = sorted(pair, key=lambda i: (min(sf[i]['arrival'],ai[i]['arrival']), sf[i]['dispatch_id']))
    return dict(schema='ServeFold.pdcompare/1', version=summary['version'],
                external_sha256=hashlib.sha256(external.read_bytes()).hexdigest(),
                config_sha256=summary['config_sha256'], sf=a, aisim=b, changes=changes,
                earliest_event=earliest_event(sf, ai),
                first_changed={key: next((i for i in order if sf[i][key]!=ai[i][key]), None) for key in fields},
                requests=pair)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('live', type=Path)
    p.add_argument('external', type=Path)
    args = p.parse_args()
    print(json.dumps(compare(args.live, args.external), indent=2))
