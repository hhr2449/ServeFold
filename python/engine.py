"""Native stream sessions. Every session owns a single immutable trace index."""
import json
import subprocess
from pathlib import Path

CORE = Path(__file__).resolve().parents[1] / 'bin' / 'servefold'
MODES = {'auto': 'auto', 'reference': 1, 'physical': 2, 'exact': 110, 'stream': 120, 'adaptive': 121, 'legacy': 'legacy', 'compact': 71, 'mixed': 82,
         'span': 79, 'segments': 81, 'epoch': 73, 'scan': 85, 'pause': 86, 'head': 101}
ARRAY = (71, 82, 85, 86, 110, 120, 121)
MEMORY = ('state_slots request_bytes input_bytes input_buffer_bytes '
          'request_state_bytes request_index_bytes cache_state_bytes calendar_bytes dynamic_bytes '
          'static_input_bytes cache_index_bytes work_buffer_bytes rank_bytes stats_bytes output_buffer_bytes '
          'engine_bytes accounted_bytes vm_kib source_bytes auxiliary_bytes output_bytes').split()
MEASURES = ('n done delivered generated admissions hit preempt computed steps p90_ttft p90_e2e '
            'initial_hits redo_tokens reprocessed first_send_ns last_send_ns last_finish_ns '
            'finish_ns drain_ns p90_ttft_ns p90_e2e_ns virtual_ns cancel').split()


def binary(a):
    suffix = '-H' if a.reclaim == 'head' else ''
    if a.page_size != 16:
        suffix += f'-p{a.page_size}'
    return CORE.with_name('servefold'+suffix)


def verify_reclaim(result, expected):
    actual = 'tail' if result.get('anonymous_tail') else 'head'
    if actual != expected:
        raise RuntimeError(f'reclaim mismatch: requested {expected}, native binary uses {actual}')


def resolve(a, data, cell):
    p, b, q, k, policy = (cell[x] for x in ('pages', 'batch', 'budget', 'chunk', 'policy'))
    cap = 4096 if a.profile else 65536
    width = 64 if a.profile else 2048
    if not (data['min_pages'] <= p <= 2**31-1 and 1 <= b <= width and b <= q <= cap and 0 <= k <= 65536):
        raise ValueError(f"invalid cell {cell}, require pages >= {data['min_pages']}, "
                         f"1 <= batch <= {width}, batch <= budget <= {cap}, 0 <= chunk <= 65536")
    if a.epoch:
        period, budget, chunk = map(int, a.epoch.split(','))
        if not (1 <= period <= 2**31-1 and b <= budget <= cap and 0 <= chunk <= 65536):
            raise ValueError('invalid epoch H,budget,chunk')
    feedback = a.fair_chunk is not None or a.surge is not None
    if feedback:
        if a.epoch or a.atomic_prefill or (a.fair_chunk is not None and
                (k or a.surge or not 1 <= a.fair_chunk <= 65536)):
            raise ValueError('incompatible feedback policy or invalid minimum')
        if a.surge:
            t, high, chunk = map(int, a.surge.split(','))
            if not (1 <= t < 2**31 and b <= high <= cap and 0 <= chunk <= 65536):
                raise ValueError('invalid surge threshold,budget,chunk')
    dynamic = bool(a.epoch or feedback or policy == 'decode_first')
    if a.admission in ('align','slack') and (dynamic or a.atomic_prefill or a.cancel or data['tree_rows']):
        raise ValueError('align and slack require fixed FCFS with external arrivals and no cancellation')
    private = not (data['tree_rows'] or data['shared_ids'] or data['widths'])
    mode = MODES[a.engine]
    reason = 'explicit'
    if mode in (120,121) and data['tree_rows']:
        raise ValueError('stream engines need external arrivals')
    if a.local_decode and mode not in (120,121):
        raise ValueError('--local-decode requires stream or adaptive')
    if a.local_decode and (a.step or a.no_pure):
        raise ValueError('--local-decode conflicts with --step and --no-pure')
    if a.grant_reuse and (mode not in (120,121) or a.requests or feedback or a.epoch or a.atomic_prefill):
        raise ValueError('--grant-reuse requires static aggregate stream or adaptive')
    if a.rank_replay and (mode not in (120,121) or a.requests or a.action not in ('run','search')):
        raise ValueError('--rank-replay requires a stream or adaptive aggregate run/search')
    if a.direct_paths and (mode not in (120,121) or private or not data['apc']):
        raise ValueError('--direct-paths requires a shared stream or adaptive workload')
    if a.resident and (mode not in (120,121) or not private):
        raise ValueError('--resident requires a private stream engine')
    if a.atomic_prefill and (a.epoch or k or data['longest'] > q):
        raise ValueError('atomic prefill requires chunk=0, static budget >= max(prompt+output-1)')
    if a.cancel:
        if data['tree_rows'] or mode not in ('auto', 1):
            raise ValueError('cancellation requires external rows and auto or reference')
        mode, reason = 1, 'round_boundary_cancellation'
    extended = feedback or b > 64 or a.page_size != 16 or a.atomic_prefill or a.admission != 'grant' or a.clock == 'stages'
    if mode == 'auto' and (extended or not data['apc']):
        mode, reason = 110, 'extended_control'
    if mode not in (1, 2, 110, 120, 121) and (extended or not data['apc']):
        if mode == 'legacy' and not data['apc'] and not dynamic and not extended:
            mode, reason = 0, 'apc_off_immediate'
        else:
            raise ValueError('select auto, exact or reference for extended controls or APC off')
    if mode in ('auto','legacy'):
        if dynamic:
            mode, reason = 73, 'changing_grants'
        elif private:
            mode, reason = 82, 'private_array'
        else:
            mode, reason = 'auto', 'adaptive_shared'
    if dynamic and mode == 101:
        raise ValueError('head requires static FCFS')
    if (a.no_mixed or a.no_pure) and mode not in (*ARRAY, 73, 79, 81):
        raise ValueError('select an array or span engine for individual jump switches')
    domain = bool(private and data['apc'] and not dynamic and not a.profile and a.clock=='position' and not a.atomic_prefill and mode in ARRAY)
    tiled = a.tiles and domain and mode in (71,82)
    width_domain = bool((a.shared_width or a.policy_reuse) and not private and data['apc'] and not data['tree_rows']
                        and not feedback and not a.epoch and mode in ('auto',73,110,120,121))
    return dict(cell, page_size=a.page_size, admission=a.admission, clock='profile' if a.profile else a.clock,
                atomic_prefill=a.atomic_prefill, backend=mode, reclaim=a.reclaim, requested_engine=a.engine, dispatch_reason=reason,
                width_domain=width_domain,
                fallback_reason='tiles_unsupported' if a.tiles and not tiled else '',
                proof_domain=domain, tiled=tiled)


def command(a, data, cell, trace, limits):
    mode = cell['backend']
    cmd = [str(binary(a)), str(trace), 'stream', str(cell['pages']), str(a.lanes), str(mode),
           str(cell['batch']), str(cell['budget']), str(data['apc']), str(('grant','known','align','slack').index(a.admission)), '0']
    if a.profile or a.clock == 'stages':
        cmd += [str(2**63-1)]*2 + [str(a.profile.resolve()) if a.profile else 'fixed']
    if a.cancel:
        cmd.append('--cancel='+str((a.out/'cancel.txt').resolve()))
    if a.atomic_prefill:
        cmd.append('--atomic-prefill')
    if a.grant_reuse:
        cmd.append('--envelope16')
    if a.local_decode:
        cmd += ['--calendar=1','--wheel','--trim']
    if a.rank_replay:
        cmd.append('--rank-replay')
    if a.direct_paths:
        cmd.append('--direct16')
    if a.resident:
        cmd.append('--resident16')
    if a.action == 'judge':
        cmd.append('--verdict')
    if mode in (110,120,121):
        cmd += ['--guard=gap']
        if data['apc']:
            cmd += ['--join=protect','--width=65536' if a.page_size == 8 else '--width=32768']
    elif mode not in (0, 1, 2, 'auto'):
        cmd += ['--guard=gap', '--join=protect', '--width=32768', '--reg=depth']
    if cell['policy'] == 'decode_first':
        cmd.append('--decode-first')
    if mode in (120,121):
        cmd.append('--cells16')
    if a.fair_chunk:
        cmd.append('--fair-chunk=' + str(a.fair_chunk))
    if a.surge:
        cmd.append('--surge=' + a.surge)
    if a.epoch:
        cmd.append('--epoch=' + a.epoch)
    if cell['tiled']:
        mask = int(not a.no_batch_reuse) + 2*int(not a.no_capacity_reuse)
        cmd.append(f'--tiles={mask}')
    if a.no_pure:
        cmd.append('--no-pure')
    if a.no_mixed:
        cmd.append('--no-mixed')
    if a.step:
        cmd.append('--step')
    if limits and not a.no_early and mode not in (0,1,2) and not data['tree_rows']:
        if mode not in (120,121) and not a.issued_only and not cell['tiled']:
            cmd.append('--deadlines')
        cmd.extend([f'--first-limit={limits[0]}', f'--end-limit={absolute(data, limits)}'])
    return cmd


def absolute(data, limits):
    return min(2**63-1, limits[2] + data['last' if limits[1] == 'drain_ns' else 'first'])


def group(c):
    return c['budget'], c['policy'], str(c['backend'])


class Stream:
    def __init__(self, args, data, trace, limits):
        self.a, self.data, self.trace, self.limits = args, data, trace, limits
        self.proc = self.key = None
        self.starts = 0
        self.index_s = 0.

    def close(self):
        if self.proc:
            proc, self.proc = self.proc, None
            proc.stdin.close()
            proc.stdout.close()
            if proc.wait():
                raise RuntimeError(f'native exit {proc.returncode} for {proc.args}')

    def run(self, cell):
        multi = cell['backend'] in (120,121)
        key = cell['backend'] if multi else group(cell)
        if self.key != key:
            self.close()
            self.key = key
            cmd = command(self.a, self.data, cell, self.trace, self.limits)
            self.proc = subprocess.Popen(cmd, cwd=self.a.out, text=True, stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE)
            self.starts += 1
            initial = True
        else:
            initial = False
        label = f"request-{cell['ordinal']}" if self.a.requests else '-'
        args = [cell['ordinal']] if cell['tiled'] else []
        if multi:
            args = [cell['budget'], int(cell['policy']=='decode_first')]
        print(cell['pages'], cell['batch'], cell['chunk'], label, *args, file=self.proc.stdin, flush=True)
        line = self.proc.stdout.readline()
        if not line:
            self.close()
            raise RuntimeError(f"no result for {cell}")
        r = json.loads(line)
        verify_reclaim(r, self.a.reclaim)
        if initial:
            self.index_s += sum(r[k] for k in ('parse_s', 'prep_s', 'join_s', 'layout_s', 'model_s'))
        if any(cell[k] != r[k] for k in ('pages', 'batch', 'budget', 'chunk')):
            raise RuntimeError('native stream lost synchronization')
        simulated = r.get('simulated_requests', r['n'])
        if cell['tiled'] and r['rollbacks']:
            cell = dict(cell, fallback_reason='cut_overlap')
        if cell['tiled'] and not r['rollbacks']:
            for k in ('peak_live', 'min_free', 'failed'):
                r.pop(k)
        if self.a.action == 'judge':
            return dict(r, **cell, status='pass' if r['pass'] else 'fail', executed=True, resolved_engine=r['mode'])
        if r['rejected']:
            return dict(cell, **{k: r[k] for k in ('mode','misses','expired','cursor','steps','iterations','done','n',
                        'run_s','kernel_cpu_s','rss_kb','fill_rounds','jump_steps','virtual_ns','simulated_requests',
                        'reused_requests','capacity_requests','rollbacks','proof','fill_visits','fill_runs',
                        'ids','peak_live','min_free','reorders','failed','preempt','budget_floor','chunk_floor',
                        'budget_closed','strict_budget','strict_chunk',*MEMORY) if k in r},
                        status='early_reject', executed=bool(simulated), resolved_engine=r['mode'],
                        reason='ttft' if r['misses'] > r['n']//10 else
                               'overdue' if r['expired'] > r['n']//10 else 'clock')
        if r['done'] + r['cancel'] != self.data['requests'] or (not self.a.cancel and
                (r['cancel'] or r['delivered'] != self.data['output_tokens'])):
            raise RuntimeError(f'incomplete output for {cell}')
        if self.a.requests:
            src = self.a.out / f"{label}.{r['pages']}.{cell['backend'] if cell['backend'] != 'auto' else 58}.csv"
            src.replace(self.a.out / f"requests_{cell['ordinal']}.csv")
        r.update(cell)
        r.update(status='complete' if simulated else 'tile_reuse',
                 executed=bool(simulated), resolved_engine=r['mode'],
                 p90_ttft_ns=r['p90_ttft'], p90_e2e_ns=r['p90_e2e'],
                 finish_ns=r['last_finish_ns']-r['first_send_ns'],
                 drain_ns=r['last_finish_ns']-r['last_send_ns'])
        if self.a.cancel:
            r['finish_ns'] = r['virtual_ns'] - self.data['first']
            r['drain_ns'] = r['virtual_ns'] - self.data['last']
        if r['finish_ns'] > 0:
            r['tokens_per_s'] = r['generated']*1e9/r['finish_ns']
            r['requests_per_s'] = r['done']*1e9/r['finish_ns']
        return r


def envelope(cell, sources, a):
    for s in sources:
        if s['status'] not in ('complete','early_reject'):
            continue
        changed = s['policy'] != cell['policy']
        if changed:
            # Decode-first uses a stable partition, so a source that
            # never reordered is an FCFS witness. With no effective cap,
            # only the last active row can be an incomplete prefill.
            unlimited = not s['chunk'] or s['chunk'] >= s['budget']
            if not (a.policy_reuse and (unlimited or
                    (s['policy']=='decode_first' and s['reorders']==0))):
                continue
        b, q, k = cell['batch'], cell['budget'], cell['chunk'] or 2**31-1
        peak = s['peak_live']
        if b < peak or (b > s['batch'] == peak) or (b != s['batch'] and a.no_batch_reuse):
            continue
        if cell['pages'] != s['pages']:
            if (a.no_capacity_reuse or s['ids'] or s['admission'] != 'grant'
                    or s['failed'] or s['preempt'] or cell['pages'] < s['pages']-s['min_free']):
                continue
        least = max(peak,s['budget_floor'])
        if q < least or k < s['chunk_floor'] or (s['budget_closed'] and q != s['budget']):
            continue
        if s['strict_budget'] != 2**31-1 and not (
                q == s['strict_budget'] or k == s['strict_chunk'] or
                (q == least and k == s['chunk_floor'])):
            continue
        if s['status'] == 'early_reject':
            # The observed prefix alone disproves the fixed decision.
            # Do not claim any statistics about the unseen suffix.
            return dict(cell, status='bound', executed=False, source=s['ordinal'],
                        reason='rejected_prefix', proof_peak=peak, proof_free=s['min_free'])
        return dict(cell, **{key:s[key] for key in (*MEASURES,'tokens_per_s','requests_per_s') if key in s},
                    status='reused', executed=False, source=s['ordinal'], reason='grant_envelope+policy' if changed else 'grant_envelope',
                    proof_peak=peak, proof_free=s['min_free'])


def certificate(cell, sources, a):
    if a.grant_reuse:
        return envelope(cell,sources,a)
    if not (cell['proof_domain'] or cell['width_domain']) or cell['tiled'] or a.requests:
        return None
    for s in sources:
        if (s['chunk'] != cell['chunk'] or s['budget'] != cell['budget']
                or s['status'] != 'complete' or not (s['proof_domain'] or s['width_domain'])):
            continue
        narrow = s['batch'] != cell['batch']
        grow = s['pages'] != cell['pages']
        changed = s['policy'] != cell['policy']
        if changed:
            # With no independent chunk limit any unfinished prompt uses
            # the entire remaining budget and is last. For smaller chunks,
            # a decode-first source must have performed no reordering.
            if not (a.policy_reuse and s['width_domain'] and cell['width_domain']):
                continue
            unlimited = not cell['chunk'] or cell['chunk'] >= cell['budget']
            if not unlimited and not (s['policy']=='decode_first' and s['reorders']==0):
                continue
        if narrow and cell['width_domain'] and not a.shared_width:
            continue
        # When H<B the source never reached the width cap.
        # A larger cap cannot introduce a first difference either.
        if grow and not cell['proof_domain']:
            continue
        if narrow and (a.no_batch_reuse or not 0 < s['peak_live'] <= cell['batch']
                       or cell['batch'] > s['batch'] == s['peak_live']):
            continue
        if grow and (a.no_capacity_reuse or s['pages'] >= cell['pages'] or s['min_free'] < 0
                     or s['failed'] or s['preempt']):
            continue
        return dict(cell, **{k:s[k] for k in (*MEASURES,'tokens_per_s','requests_per_s') if k in s}, status='reused', executed=False,
                    source=s['ordinal'], reason='+'.join(k for k,v in [('policy',changed),('width',narrow),('capacity',grow)] if v),
                    proof_peak=s['peak_live'], proof_free=s['min_free'])
    return None
