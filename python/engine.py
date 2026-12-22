"""Native stream sessions. Every session owns a single immutable trace index."""
import json
import subprocess
from pathlib import Path

CORE = Path(__file__).resolve().parents[1] / 'bin' / 'servefold'
MODES = {'auto': 'auto', 'reference': 1, 'compact': 71, 'mixed': 82,
         'span': 79, 'segments': 81, 'epoch': 73, 'scan': 85, 'pause': 86, 'head': 101}
ARRAY = (71, 82, 85, 86)
MEASURES = ('n done delivered generated admissions hit preempt computed steps p90_ttft p90_e2e '
            'initial_hits redo_tokens reprocessed first_send_ns last_send_ns last_finish_ns '
            'finish_ns drain_ns p90_ttft_ns p90_e2e_ns virtual_ns').split()


def binary(a):
    return CORE.with_name('servefold-H') if a.reclaim == 'head' else CORE


def resolve(a, data, cell):
    p, b, q, k, policy = (cell[x] for x in ('pages', 'batch', 'budget', 'chunk', 'policy'))
    cap = 4096 if a.profile else 65536
    if not (data['min_pages'] <= p <= 2**31-1 and 1 <= b <= 64 and b <= q <= cap and 0 <= k <= 65536):
        raise ValueError(f"invalid cell {cell}, require pages >= {data['min_pages']}, "
                         f"1 <= batch <= 64, batch <= budget <= {cap}, 0 <= chunk <= 65536")
    if a.epoch:
        period, budget, chunk = map(int, a.epoch.split(','))
        if not (1 <= period <= 2**31-1 and b <= budget <= cap and 0 <= chunk <= 65536):
            raise ValueError('invalid epoch H,budget,chunk')
    dynamic = bool(a.epoch or policy == 'decode_first')
    private = not (data['tree_rows'] or data['shared_ids'] or data['widths'])
    mode = MODES[a.engine]
    reason = 'explicit'
    if not data['apc']:
        if dynamic or mode not in ('auto', 1):
            raise ValueError('APC off requires static FCFS and auto or reference')
        mode, reason = 0, 'apc_off_immediate'
    elif mode == 'auto':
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
    domain = bool(private and data['apc'] and not dynamic and not a.profile and mode in ARRAY)
    tiled = a.tiles and domain and mode in (71,82)
    width_domain = bool((a.shared_width or a.policy_reuse) and not private and data['apc'] and not data['tree_rows']
                        and not a.epoch and mode in ('auto',73))
    return dict(cell, backend=mode, reclaim=a.reclaim, requested_engine=a.engine, dispatch_reason=reason,
                width_domain=width_domain,
                fallback_reason='tiles_unsupported' if a.tiles and not tiled else '',
                proof_domain=domain, tiled=tiled)


def command(a, data, cell, trace, limits):
    mode = cell['backend']
    cmd = [str(binary(a)), str(trace), 'stream', str(cell['pages']), str(a.lanes), str(mode),
           str(cell['batch']), str(cell['budget']), str(data['apc']), '0', '0']
    if a.profile:
        cmd += [str(2**63-1)]*2 + [str(a.profile.resolve())]
    if mode not in (0, 1, 'auto'):
        cmd += ['--guard=gap', '--join=protect', '--width=16384', '--reg=depth']
    if cell['policy'] == 'decode_first':
        cmd.append('--decode-first')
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
    if limits and not a.no_early and mode not in (0,1) and not data['tree_rows']:
        if not a.issued_only and not cell['tiled']:
            cmd.append('--deadlines')
        cmd.extend([f'--first-limit={limits[0]}', f'--end-limit={absolute(data, limits)}'])
    return cmd


def absolute(data, limits):
    return min(2**63-1, limits[2] + data['last' if limits[1] == 'drain_ns' else 'first'])


def group(c):
    return c['budget'], c['policy'], c['backend']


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
        if self.key != group(cell):
            self.close()
            self.key = group(cell)
            cmd = command(self.a, self.data, cell, self.trace, self.limits)
            self.proc = subprocess.Popen(cmd, cwd=self.a.out, text=True, stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE)
            self.starts += 1
            initial = True
        else:
            initial = False
        label = f"request-{cell['ordinal']}" if self.a.requests else '-'
        args = [cell['ordinal']] if cell['tiled'] else []
        print(cell['pages'], cell['batch'], cell['chunk'], label, *args, file=self.proc.stdin, flush=True)
        line = self.proc.stdout.readline()
        if not line:
            self.close()
            raise RuntimeError(f"no result for {cell}")
        r = json.loads(line)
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
        if r['rejected']:
            return dict(cell, **{k: r[k] for k in ('mode','misses','expired','cursor','steps','iterations','done','n',
                        'run_s','kernel_cpu_s','rss_kb','fill_rounds','jump_steps','virtual_ns','simulated_requests',
                        'reused_requests','capacity_requests','rollbacks','proof','fill_visits','fill_runs') if k in r},
                        status='early_reject', executed=bool(simulated), resolved_engine=r['mode'],
                        reason='ttft' if r['misses'] > r['n']//10 else
                               'overdue' if r['expired'] > r['n']//10 else 'clock')
        if r['done'] != self.data['requests'] or r['delivered'] != self.data['output_tokens']:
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
        return r


def certificate(cell, sources, a):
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
        return dict(cell, **{k:s[k] for k in MEASURES}, status='reused', executed=False,
                    source=s['ordinal'], reason='+'.join(k for k,v in [('policy',changed),('width',narrow),('capacity',grow)] if v),
                    proof_peak=s['peak_live'], proof_free=s['min_free'])
    return None
