"""One process, one immutable input, one or more heterogeneous replica pools."""
import csv
import json
import subprocess
import time
from pathlib import Path

from engine import CORE
from workload import digest, inspect, pack_csv

ROUTES = ('rr','map','least','queue','work','kv')
ADMISSION = ('grant','known','align','slack')
GATED = ('kv-limit-step','kv-limit-scan','kv-limit','kv-suffix','kv-branch','kv-frontier')
PLANE = ('kv-plane','kv-plane-branch','kv-prices')
KV_ENGINES = PLANE + GATED + ('kv-price','kv-index','kv-batch','kv-level','kv-deep','kv-resident','kv-demand','kv-live','kv-live-scan','kv-live-step','kv-auto','kv-width','kv-guard','kv-cover')
ENGINES = ('scan','reference','heap','step','local','simple','dense','calendar','wheel','adaptive','index','prefix','solo','horizon','append') + KV_ENGINES


def arguments(sub):
    p = sub.add_parser('cluster', help='simulate independent replicas with feedback routing')
    p.add_argument('trace', type=Path)
    p.add_argument('--out', type=Path, required=True)
    spec = p.add_mutually_exclusive_group(required=True)
    spec.add_argument('--config', type=Path, help='JSON pool with instances')
    spec.add_argument('--grid', type=Path, help='JSON array of pools')
    p.add_argument('--engine', choices=ENGINES, default='scan')
    p.add_argument('--route', choices=ROUTES, default='rr')
    p.add_argument('--assignments', type=Path, help='map only, one zero-based instance per input row')
    p.add_argument('--period-ns', type=int, default=0)
    p.add_argument('--delay-ns', type=int, default=0)
    p.add_argument('--apc', choices=('on','off'))
    p.add_argument('--admission', choices=ADMISSION, default='known')
    clock = p.add_mutually_exclusive_group()
    clock.add_argument('--profile', type=Path)
    clock.add_argument('--fees', type=Path, help='AISim SF18_FPM1 metadata or exact table')
    p.add_argument('--fees-mode', choices=('memo','native','offline','replay','replay-native','replay-offline'))
    clock.add_argument('--clock', choices=('position','stages'), default='position')
    p.add_argument('--requests', action='store_true', help='single cell, emit keyed completion records')
    p.add_argument('--directory', choices=('sparse','dense'), help='actor-local group storage')
    p.add_argument('--interaction', type=Path, help='live dependency, tool and copy JSON')
    p.add_argument('--routes', action='store_true', help='single KV cell, emit sampled winner and pre-assignment score')


def pool(config):
    defaults = dict(batch=64,budget=2048,chunk=0)
    fields = ('batch','budget','pages','chunk')
    allowed = set(fields)
    if not isinstance(config,dict) or set(config)-allowed-{'instances','affinity','price'}:
        raise ValueError('expected instances and optional batch, budget, pages, chunk')
    raw = config['instances']
    rows = [{}]*raw if type(raw) is int and 1 <= raw <= 4096 else raw
    if not isinstance(rows,list) or not 1 <= len(rows) <= 4096:
        raise ValueError('instances must be a positive count or a list (maximum 4096)')
    result = []
    for row in rows:
        if not isinstance(row,dict) or set(row)-allowed:
            raise ValueError('invalid instance overrides')
        params = defaults | config | row
        if any(type(params[k]) is not int for k in fields):
            raise ValueError('integer instance settings required')
        result.append([params[k] for k in fields])
    return result


def native(cmd, data=None, env=None):
    proc = subprocess.run(cmd,input=data,capture_output=True,text=True,env=env)
    if proc.returncode:
        raise ValueError(proc.stderr.strip() or f'engine exited with {proc.returncode}')
    return [json.loads(x) for x in proc.stdout.splitlines()]


def prepare(a, *, output_lengths=None, first_send_ns=0):
    src = a.trace
    apc = int(a.apc!='off')
    extra = {}
    if src.suffix=='.csv':
        src = a.out/'input.kvt'
        with a.trace.open('rb') as f:
            if f.readline().strip()==b'TIMESTAMP,ContextTokens,GeneratedTokens':
                if first_send_ns:
                    raise ValueError('first_send_ns needs a standard CSV with arrival_ns or timestamp')
                return src,native([CORE,'--azure16',a.trace,src,str(apc)])[0]
        extra = pack_csv(a.trace,src,apc,CORE,first_send_ns=first_send_ns)
    elif src.suffix!='.kvt':
        raise ValueError('expected .csv or trusted .kvt')
    with src.open('rb') as f:
        header = f.read(20)
    if len(header)==20 and header[8:16]==bytes(8):
        meta = native([CORE,'--inspect16',src,str(header[4])])[0]
    else:
        meta = inspect(src, output_lengths=output_lengths)
    if meta.get('tree_rows') or (a.apc and meta['apc']!=apc):
        raise ValueError('expected external rows with matching APC')
    return src,meta | extra


def interaction(a,cells):
    if not a.engine.startswith('kv-live'):
        if getattr(a,'interaction',None):
            raise ValueError('--interaction requires a kv-live engine')
        return a.assignments or '-'
    if len(cells)!=1 or not a.interaction:
        raise ValueError('live engines require one pool and --interaction')
    d = json.loads(a.interaction.read_text(encoding='utf-8-sig'))
    if set(d)-{'servers','after','tools','priority','copies','owners','setup_ns','page_ns'}:
        raise ValueError('unsupported interaction field')
    def fields(x,required,defaults):
        keys = required+list(defaults)
        if set(x)-set(keys):
            raise ValueError('unexpected live record field')
        return [(defaults|x)[key] for key in keys]
    tools = [fields(x,['row','server','duration_ns'],{'timeout_ns':0,'retry_server':-1}) for x in d.get('tools',[])]
    copies = [fields(x,['at_ns','source','target','row','pages'],{}) for x in d.get('copies',[])]
    edges, priority = d.get('after',[]), d.get('priority',[])
    if any(len(x)!=3 for x in edges) or any(len(x)!=2 for x in priority):
        raise ValueError('expected [parent,child,lag] and [row,priority]')
    header = [d.get('servers',0),len(edges),len(tools),len(priority),len(copies),int('owners' in d),
              d.get('setup_ns',0),d.get('page_ns',1000)]
    out = a.out/'interaction.txt'
    with out.open('w') as f:
        for row in [header,*edges,*tools,*priority,*copies,d.get('owners',[])]:
            if any(type(x) is not int for x in row):
                raise ValueError('integer live field required')
            print(*row,file=f)
    return out


def run(a, *, prepared=None, exact=None, layout="compact"):
    start = time.perf_counter()
    if (a.engine in KV_ENGINES or a.routes) and a.route!='kv':
        raise ValueError('KV engines and --routes require --route kv')
    if (a.route=='map')!=(a.assignments is not None):
        raise ValueError('map requires --assignments, other policies do not use a map')
    if (a.period_ns or a.delay_ns) and a.route in ('rr','map'):
        raise ValueError('only feedback routes have timing parameters')
    if min(a.period_ns,a.delay_ns)<0 or max(a.period_ns,a.delay_ns)>=2**63:
        raise ValueError('routing times must fit nonnegative int64 nanoseconds')
    raw = json.loads((a.config or a.grid).read_text(encoding='utf-8-sig'))
    if a.config:
        raw = [raw]
    if not isinstance(raw,list) or not raw or ((a.requests or a.routes) and len(raw)!=1):
        raise ValueError('provide at least one pool and only one for --requests or --routes')
    cells = [pool(item) for item in raw]
    if a.engine in PLANE and (len(cells)!=1 or len(cells[0])!=1 or a.requests or a.routes):
        raise ValueError('kv-plane needs a single instance template and summary output')
    a.out.mkdir(parents=True)
    if prepared is None:
        src,meta = prepare(a)
        checksum = None
    else:
        src,meta,checksum = prepared
    import os
    env = os.environ.copy()
    if getattr(a,'directory',None):
        env['SERVEFOLD_SPARSE'] = '1' if a.directory=='sparse' else '0'
    payload = [str(len(cells))]
    for cell,config in zip(cells,raw):
        payload.append(str(len(cell)))
        payload.extend(' '.join(map(str,x)) for x in cell)
        if a.engine=='kv-price':
            pair = config['price']
            if not isinstance(pair,list) or len(pair)!=2 or any(type(x) is not int or not 0<=x<2**31 for x in pair) or pair[1]==0:
                raise ValueError('price must be [nonnegative numerator,positive denominator]')
            payload.append(' '.join(map(str,pair)))
        elif 'price' in config:
            raise ValueError('price requires kv-price')
        if a.engine in GATED:
            limit = config.get('affinity',2**31-1)
            if type(limit) is not int or not 0<=limit<2**31:
                raise ValueError('affinity must be an unfinished count in [0,2^31)')
            payload.append(str(limit))
        elif 'affinity' in config:
            raise ValueError('affinity requires a gated KV engine')
    binary = CORE.with_name('servefold-cluster')
    clock = a.profile.resolve() if a.profile else a.clock
    if a.fees:
        env['SERVEFOLD_FEES18'] = str(Path(__file__).with_name('fees18.py').resolve())
        clock = '@'+(a.fees_mode or 'memo')+':'+str(a.fees.resolve())
    elif a.fees_mode:
        raise ValueError('--fees-mode requires --fees')
    cmd = [binary,src,str(meta['apc']),str(ADMISSION.index(a.admission)),clock,
           str(ROUTES.index(a.route)),a.engine,str(a.period_ns),str(a.delay_ns),interaction(a,cells),
           a.out/'requests.csv' if a.requests else '-']
    if exact is not None:
        flag={"compact":"--measure22","resident":"--resident22","bounded":"--bounded22",
              "buffer":"--buffer22","inplace":"--inplace22","archive":"--table22"}[layout]
        cmd.extend([flag,*map(str,exact)])
        if layout=="archive":
            cmd.append(a.out/'latencies.bin')
    if a.routes:
        cmd.append(a.out/'routes.csv')
    ready = time.perf_counter()
    rows = native(cmd,'\n'.join(payload)+'\n',env)
    stop = time.perf_counter()
    if a.engine in GATED or a.engine=='kv-price':
        if 'actors_used' not in rows[0]:
            raise RuntimeError('rebuild bin/servefold-cluster for affinity support')
        for k,row in enumerate(rows):
            if row.get('reuse_of',-1)>=0:
                continue
            while len(row['actors'])<len(cells[k]):
                row['actors'].append(dict(done=0,finish_ns=0,busy_ns=0,steps=0,hits=0,computed=0,preempt=0))
    for k,row in enumerate(rows):
        source = row.get('reuse_of',-1)
        if source<0:
            continue
        original = rows[source]
        names = ('instances','done','delivered','p90_ttft_ns','p90_e2e_ns','finish_ns','drain_ns',
                 'busy_ns','computed','preempt','hit_tokens','initial_hits','redo_tokens','steps','actors')
        row.update({name:original[name] for name in names})
        if "committed_prefill_tokens" in original:
            row["committed_prefill_tokens"] = original["committed_prefill_tokens"]
        if a.engine in GATED:
            row.update(instances=len(cells[k]),actors_used=original['actors_used'],
                       limit=raw[k].get('affinity',2**31-1),tight=original['tight'],spare=original['spare'])
            used = row['actors_used']
            idle = dict(done=0,finish_ns=0,busy_ns=0,steps=0,hits=0,computed=0,preempt=0)
            row['actors'] = original['actors'][:used]+[idle]*(len(cells[k])-used)
    if a.engine in PLANE and (not rows or 'spare' not in rows[0]):
        raise RuntimeError('rebuild bin/servefold-cluster for trajectory enumeration')
    if (a.engine not in PLANE and len(rows)!=len(cells)) or any(r['done']!=meta['requests'] or r['delivered']!=meta['output_tokens'] for r in rows):
        raise RuntimeError('incomplete cluster output')
    if a.engine in KV_ENGINES and 'kv_index_bytes' not in rows[0]:
        raise RuntimeError('rebuild bin/servefold-cluster for the V18 KV engines')
    if exact is not None:
        measurement = rows[0].pop('exact22')
    with (a.out/'surface.csv').open('w',newline='') as f:
        w = csv.DictWriter(f,fieldnames=[k for k in rows[0] if k!='actors'],extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)
    info = dict(args=vars(a),input=meta,configs=raw,command=cmd,sha256=checksum or digest(src),
                engine_sha256=digest(binary),prepare_s=ready-start,native_s=stop-ready,rows=rows)
    if exact is not None:
        info["exact22"] = measurement
    if a.fees:
        info['fees_sha256'] = digest(a.fees)
    if getattr(a,'interaction',None):
        info['interaction_sha256'] = digest(a.interaction)
    if a.profile:
        info['profile_sha256'] = digest(clock)
    (a.out/'run.json').write_text(json.dumps(info,indent=2,default=str)+'\n')
    return dict(surface=str(a.out/'surface.csv'),cells=len(rows),requests=meta['requests'],
                elapsed_s=time.perf_counter()-start)
