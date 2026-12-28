"""One pending native fork, sibling overrides, ordinary C28 result pairs."""
import argparse
from hashlib import sha256
import shutil
import subprocess
from pathlib import Path

import runstate
import study


def device_plan(method='fork'):
    """Use the same device workload and tariffs for both eligible P overrides."""
    if method not in ('fork','replay'):
        raise ValueError("choose fork or replay")
    # Only locked06 requests the G05 ABI audit. V22 also supports assignment callbacks.
    plan = study.Study.load(Path(__file__).parent/'studies/device/history.json')
    spec = plan.spec
    logical,_ = spec['common'].pop('target')
    patch = dict(spec['runs']['memory'],branch=method)
    if method=='replay':
        patch.pop('share_prefix')
    spec['runs'] = {f'worker{p}':dict(patch,target=[logical,p]) for p in (0,1)}
    spec['rates'] = {label:spec['rates']['memory'] for label in spec['runs']}
    return plan


def _plan(api, frozen):
    runs = frozen['runs']
    rates = frozen.get('rates') or {}
    if len(runs) < 2:
        raise ValueError("use an ordinary fork for a single intervention")
    primary = next(iter(runs))
    workers = {}
    baseline = None
    for label,cfg in runs.items():
        common = cfg.copy()
        target = common.pop('target',None)
        if not isinstance(target,list) or len(target)!=2:
            raise ValueError(f"{label}: expected a logical ID and worker")
        logical,p = target
        if (cfg.get('branch') not in ('fork','replay') or type(logical) is not int or logical<0
                or type(p) is not int or p<0 or p in workers):
            raise ValueError("expected distinct P overrides at one cut")
        signature = runstate.seal([common,logical,rates.get(label)])
        if baseline is None:
            baseline = signature
        elif signature!=baseline:
            raise ValueError(f"{label}: only target P may differ, use independent cells")
        workers[p] = label
    args = api.command(runs[primary])
    for p,label in workers.items():
        if label != primary:
            flag = '--fork-p' if runs[primary]['branch']=='fork' else '--replay-p'
            args.extend([flag,str(p)])
    # Keep the actual changed order identical under either method.
    order = [*list(runs)[1:],primary]
    return dict(argv=[*args,'--out','native'],order=order,primary=primary,
                declared=list(runs),worker={label:p for p,label in workers.items()},
                logical_id=runs[primary]['target'][0],attempt=runs[primary].get('attempt',0))


def _receipts(api,root):
    return {name:api.digest(root/name) for name in
            ('same-cut-launch.json','native.stdout','native.stderr','native/replay.csv','native/prefix.csv')}


def check_group(api,root,m):
    """Called by C28 check_manifest only for grouped launches."""
    frozen = api.read_json(root/'study.json')
    launch = _plan(api,frozen)
    expected = dict(**launch,exit=0,files=_receipts(api,root))
    if (api.read_json(root/'same-cut-launch.json')!=launch or m['cut_group']!=expected
            or m['jobs'].keys()!=frozen['runs'].keys()):
        raise ValueError("incomplete or changed same-cut process receipt")
    order = launch['order']
    summary = _pair_lines(root/'native.stdout',len(order))
    replay = _pair_lines(root/'native'/'replay.csv',len(order))
    common = None
    for i,label in enumerate(order,2):
        job = m['jobs'][label]
        if (job.get('argv_role')!='projection' or job['state']!='done' or job['exit']!=0
                or job['argv']!=runstate.argv_for(api,label,frozen['runs'][label])):
            raise ValueError(f"{label}: invalid same-cut projection")
        prefix = 'results/'+label+'/'
        outputs = job['outputs']
        base = {k[len(prefix):]:v for k,v in outputs.items() if k.startswith(prefix+'base/')}
        if ('base/cut.txt' not in base or (common is not None and base!=common)
                or outputs[label+'.stdout']!=sha256(summary[0]+summary[1]+summary[i]).hexdigest()
                or outputs[prefix+'replay.csv']!=sha256(replay[0]+replay[1]+replay[i]).hexdigest()
                or outputs[prefix+'prefix.csv']!=expected['files']['native/prefix.csv']
                or outputs[label+'.stderr']!=expected['files']['native.stderr']):
            raise ValueError(f"{label}: base or projected process records differ")
        common = base


def _pair_lines(path, count):
    # Numeric native summaries and replay rows cannot contain embedded newlines.
    lines = path.read_bytes().splitlines(keepends=True)
    if (len(lines)!=count+2 or not lines[1].startswith(b'base,')
            or any(not row.startswith(b'changed,') for row in lines[2:])):
        raise ValueError(f"{path}: incomplete native sibling output")
    return lines


def _project(root,runs,launch):
    raw = root/'native'
    order = launch['order']
    summary = _pair_lines(root/'native.stdout',len(order))
    replay = _pair_lines(raw/'replay.csv',len(order))
    for i,label in enumerate(order,2):
        p = runs[label]['target'][1]
        last = label==launch['primary']
        source = raw if last else raw/f'p{p}'
        dst = root/'results'/label
        dst.mkdir()
        # The base is made independently usable even with share_prefix. The
        # primary is last, so it may take the original rather than a copy.
        if last:
            (raw/'base').rename(dst/'base')
        else:
            shutil.copytree(raw/'base',dst/'base',copy_function=shutil.copyfile)
        (source/'changed').rename(dst/'changed')
        if runs[label]['branch']=='fork':
            (source/'copy.csv').rename(dst/'copy.csv')
        shutil.copyfile(raw/'prefix.csv',dst/'prefix.csv')
        (dst/'replay.csv').write_bytes(replay[0]+replay[1]+replay[i])
        (root/(label+'.stdout')).write_bytes(summary[0]+summary[1]+summary[i])
        shutil.copyfile(root/'native.stderr',root/(label+'.stderr'))


def run(plan,directory,binary=study.BINARY):
    """Publish one complete Results directory. Never run a failed group as singletons."""
    dest = Path(directory).resolve()
    binary = Path(binary).resolve(strict=True)
    version = study.read_json(study.ROOT/'C22.json')
    if not {'same-cut','fork-age'} <= set(version['extensions']):
        raise ValueError("same-cut requires the fork-age assembly")
    if dest.exists():
        raise FileExistsError(dest)
    root = dest.with_name(dest.name+'.building')
    runstate.initialize(study,root,binary,plan.spec,plan.directory,locked_group=True)
    frozen = study.read_json(root/'study.json')
    meta = study.read_json(root/'manifest.json')
    runstate.check_manifest(study,root,meta)
    launch = _plan(study,frozen)
    # Keep the actual common invocation distinct from each cell's canonical
    # standalone argv. The latter remains the existing Results binding.
    study.dump(root/'same-cut-launch.json',launch)
    with (root/'native.stdout').open('xb') as out, (root/'native.stderr').open('xb') as err:
        # Only exit 0 reaches projection and the success receipt below.
        try:
            process = subprocess.run([str(binary),*launch['argv']],cwd=root,stdout=out,stderr=err,check=True)
        except subprocess.CalledProcessError as error:
            meta['native_failure'] = dict(**launch,exit=error.returncode)
            runstate.commit(study,root,meta)
            raise
    # Only a successful real invocation can create this recovery boundary.
    # It is not a committed cell or permission to launch a standalone job.
    import recover06
    meta['native_success'] = dict(**launch,exit=process.returncode,files=recover06.inventory(study,root))
    runstate.commit(study,root,meta)
    return recover06.finish(dest,binary)


def resume(directory,binary=study.BINARY):
    import recover06
    dest = Path(directory).resolve()
    return recover06.finish(dest,binary)


def publish(directory,binary=study.BINARY):
    """Finish only verified projections after a report or publication failure."""
    dest = Path(directory).resolve()
    root = dest.with_name(dest.name+'.building')
    meta = study.read_json(root/'manifest.json')
    if 'cut_group' not in meta or dest.exists():
        raise ValueError("need a committed group and an unused destination")
    # check_manifest validates cut_group, requires every job done and checks
    # exact membership before execute can consider any pending work.
    runstate.execute(study,root,binary,study_id=meta['study_id'])
    if dest.exists():
        raise FileExistsError(dest)
    root.rename(dest)
    return study.Results(dest)


def _bound(results):
    root = results.directory
    m = study.read_json(root/'manifest.json')
    runstate.check_manifest(study,root,m)
    if not m['complete']:
        raise ValueError("need two complete studies")
    frozen = study.read_json(root/'study.json')
    for label,cfg in frozen['runs'].items():
        if cfg.get('branch') not in ('fork','replay'):
            raise ValueError("expected a two-arm control")
        if "cut_group" not in m:
            runstate.check_cell(study,root,m,label,cfg)
        runstate.verify_cut(study,root/'results'/label,cfg)
    return m,frozen


def _logical_files(root,label,job):
    # Only nonempty shared prefixes need new reads. Otherwise the verified
    # inventory already contains the digest of the entire logical file.
    target = root/'results'/label
    shared = (target/'changed'/'suffix').is_dir()
    parts = study.prefix_parts(target/'changed') if shared else {}
    files = {'stdout':job['outputs'][label+'.stdout']}
    for key,digest in job['outputs'].items():
        name = key.removeprefix('results/'+label+'/')
        if name.startswith('base/'):
            files[name] = digest
        elif name.startswith('changed/'):
            leaf = name.removeprefix('changed/')
            if shared:
                if not leaf.startswith('suffix/'):
                    raise ValueError(f"unexpected shared output {key}")
                leaf = leaf.removeprefix('suffix/')
                n = parts.get(leaf,0)
                if n:
                    h = sha256()
                    for block in study.prefix_blocks(target/'changed',leaf,n):
                        h.update(block)
                    with (root/key).open('rb') as source:
                        for block in iter(lambda:source.read(65536),b''):
                            h.update(block)
                    digest = h.hexdigest()
            files['changed/'+leaf] = digest
    return files


def compare_results(group,control):
    """Audit complete business outputs of Results under the same installed build."""
    left,a = _bound(group)
    right,b = _bound(control)
    if any(c.get('branch')!='fork' for c in a['runs'].values()):
        raise ValueError("first study must use fork")
    for field in ('package_id','binary_sha256','release','inputs'):
        if left[field]!=right[field]:
            raise ValueError(f"different {field}")
    methods = {c.get('branch') for c in b['runs'].values()}
    if len(methods)!=1 or not methods <= {'fork','replay'}:
        raise ValueError("choose a single control method")
    method, = methods
    grouped = 'cut_group' in left
    paired = 'cut_group' in right
    if (paired and not grouped) or (paired==grouped and method!='replay'):
        raise ValueError("match fork with replay or compare grouping to independent pairs")
    if list(a['runs'])!=list(b['runs']):
        raise ValueError("different declaration order")
    for c in b['runs'].values():
        c['branch'] = 'fork'
    if method=='replay':
        for plan in (a,b):
            for c in plan['runs'].values():
                c.pop('share_prefix',None)
                c.pop('defer_suffix',None)
    if runstate.seal(a)!=runstate.seal(b):
        raise ValueError("different frozen settings, provenance or rates")
    diagnostics = {}
    count = 0
    for label in a['runs']:
        before = _logical_files(group.directory,label,left['jobs'][label])
        after = _logical_files(control.directory,label,right['jobs'][label])
        if before.keys()!=after.keys():
            raise ValueError(f"{label}: different output inventory")
        for name in sorted(before):
            if before[name]!=after[name]:
                if method=='replay' and name=='changed/retention.csv':
                    stats = []
                    for result in (group,control):
                        row, = study.rows(result.directory/'results'/label/'changed','retention')
                        stats.append({k:int(row.pop(k)) for k in
                                      ('fork_rows','vector_slots','scratch_slots','turn_bytes')})
                        if result is group:
                            invariant = row
                        elif row!=invariant or stats[-1]['fork_rows']!=0:
                            raise ValueError(f"{label}: inconsistent retention ledger")
                    diagnostics[label] = stats
                    continue
                raise ValueError(f"{label}: output differs at {name}")
            count += 1
    if left['reports']!=right['reports']:
        raise ValueError("different committed study reports")
    keys = ('package_id','binary_sha256','study_id','study_sha256','snapshot_sha256')
    return dict(method=method,matched_files=count,retention_differences=diagnostics,
                fork_grouped=grouped,control_grouped=paired,
                reports=left['reports'],group={k:left[k] for k in keys},
                control={k:right[k] for k in keys})


def main():
    p = argparse.ArgumentParser(description=__doc__)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument('--study',type=Path)
    src.add_argument('--device',action='store_true')
    src.add_argument('--publish',action='store_true')
    p.add_argument('out',type=Path)
    p.add_argument('--binary',type=Path,default=study.BINARY)
    args = p.parse_args()
    if args.publish:
        result = publish(args.out,args.binary)
    else:
        plan = device_plan() if args.device else study.Study.load(args.study)
        result = run(plan,args.out,args.binary)
    print(result.directory)


if __name__=='__main__':
    main()
