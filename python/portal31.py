"""Top-level command discovery for source and installed ServeFold trees."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

from version20 import VERSION

ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / 'modules/replay'
INTRO = """ServeFold {version}   ·   CPU simulation for LLM serving

Start with an editable workload
  servefold example fast --out job.json
  servefold audit run job.json --backend fast --audit --out result.json
  servefold audit explain result.json --out result.html

Choose a workflow
  audit upgrade    compare vLLM scheduling rules and find the first difference
  audit scan       screen capacity choices and optionally verify with vLLM
  audit bridge     prepare compatible inputs for two service models
  live24           simulate a dynamic request graph, tools, KV transfer and P/D
  batch24          compare service plans on a shared graph
  study24          pick a deployment and replay the selected plan
  j1 / j2          evaluate replica pools and separate prefill/decode stages
  run / search     run the original CSV or KVT1 model and its capacity grid

Discovery
  doctor           inspect local engines and prerequisites without running a model
  example --list   show packaged inputs
  catalog          discover all commands by task; use --json for automation
  audit --help     show scripted replay commands including compare and intervals

Use servefold COMMAND --help for options. Fast runs without a vLLM installation.
The original run, compare and replay commands keep their historical meanings."""

EXAMPLES = {
    'fast': ('modules/replay/examples/demo.json',
             'audit run {case} --backend fast --audit --out result.json'),
    'upgrade': ('modules/replay/examples/upgrade/solo.json',
                'audit upgrade {case} --from 0.30.0 --to 0.31.0 --ttft-ms 7 --out upgrade-report'),
    'turns': ('modules/replay/examples/turns.json',
              'audit run {case} --backend fast --audit --out turns.json'),
    'scan': ('modules/replay/examples/scan.json', 'audit scan {case} --out capacity.json'),
    'joint': ('examples/live24/parents.json', 'live24 --config {case} --out joint-output'),
    'batch': ('examples/live24/batch.json', 'batch24 --config {case} --out batch-output'),
}
CLASSIC = {
    'run': 'simulate one CSV or KVT1 input', 'search': 'evaluate a configuration grid',
    'ask': 'find a minimum feasible capacity', 'pick': 'select from a stored surface',
    'judge': 'check one configuration against SLOs', 'simulate': 'run a cluster or PD configuration',
    'cluster': 'route across independent replicas', 'tier': 'model host offload and GPU reentry',
    'flow': 'evaluate conditional requests and FIFO tools', 'pd': 'separate prefill and decode',
    'certify': 'find a feasible KV price band', 'demo': 'run the historical two-replica example',
}
AUDITS = {
    'run': 'run a scripted request graph', 'batch': 'replay JSON Lines in one session',
    'compare': 'verify behavior against a reference', 'upgrade': 'compare two scheduler targets',
    'bridge': 'translate a compatible workload with explicit limits',
    'intervals': 'bound changes in prefill cadence from a reference audit',
    'scan': 'rank configurations for a scripted load', 'explain': 'render results offline',
    'history': 'reprice a full audit or identify the first change requiring replay',
    'diff': 'compare two stored receipts', 'port': 'compare a matrix of stored revisions',
    'reduce': 'reduce a discrepancy', 'corpus': 'check a collection of cases',
    'qwen': 'convert a local trace window', 'doctor': 'inspect scripted replay prerequisites',
}


def catalog(platform):
    commands = dict(CLASSIC)
    commands.update((key, desc) for key, (_, desc) in platform.items())
    commands.update(('audit '+key, desc) for key, desc in AUDITS.items())
    return dict(version=VERSION, commands=commands,
                examples={key: path for key, (path, _) in EXAMPLES.items()})


def audit_command(args):
    launcher = AUDIT / 'servefold'
    if not launcher.is_file():
        raise SystemExit('Missing modules/replay/servefold. Install the full ServeFold distribution.')
    env = dict(os.environ)
    env.setdefault('SF29_PYTHON', sys.executable)
    env['SERVEFOLD_AUDIT_PROG'] = 'servefold audit'
    return ['bash', str(launcher), *args], env


def doctor():
    command, env = audit_command(['doctor'])
    check = subprocess.run(command, env=env, stdout=subprocess.PIPE)
    if check.returncode:
        return check.returncode
    report = json.loads(check.stdout)
    report['distribution'] = VERSION
    report['tools'] = {}
    for key in ('servefold', 'servefold-cluster', 'servefold-pd', 'servefold-tier',
                'servefold-v21', 'cluster22', 'j1_23', 'j2_23', 'live24', 'live24-fast'):
        path = ROOT / 'bin' / key
        report['tools'][key] = path.is_file() and os.access(path, os.X_OK)
    advice = []
    if not report['fast']['available'] or not report['fast_p64']['available']:
        advice.append('Build Fast with bash modules/replay/sf29/fast/build.sh or install the Linux bundle.')
    if not all(report['tools'].values()):
        advice.append('Build the historical backends with make research24 or install the Linux bundle.')
    if not report['native']['pins_and_packages_match']:
        advice.append('PR replay needs its pinned vLLM source and interpreter. Fast does not use them.')
    report['next_steps'] = advice
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def dispatch(argv, platform):
    if not argv or argv[0] in ('--help', '-h'):
        print(INTRO.format(version=VERSION))
        return 0
    action, *args = argv
    if action == 'audit':
        cmd, env = audit_command(args or ['--help'])
        os.execvpe(cmd[0], cmd, env)
    parser = argparse.ArgumentParser(prog='servefold '+action)
    if action == 'doctor':
        parser.parse_args(args)
        return doctor()
    if action == 'catalog':
        parser.add_argument('--json', action='store_true')
        opts = parser.parse_args(args)
        data = catalog(platform)
        if opts.json:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            for key, desc in sorted(data['commands'].items()):
                print(f'{key:24} {desc}')
        return 0
    parser.add_argument('name', nargs='?', choices=EXAMPLES)
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--out', type=Path, help='new editable JSON input')
    opts = parser.parse_args(args)
    if opts.list:
        if opts.name or opts.out:
            parser.error('--list takes no workload or output')
        for name, (_, example) in EXAMPLES.items():
            print(f'{name:12} servefold {example.format(case="<file>")}')
        return 0
    if not opts.name or not opts.out:
        parser.error('select an example and --out FILE, or use --list')
    source, example = EXAMPLES[opts.name]
    try:
        opts.out.parent.mkdir(parents=True, exist_ok=True)
        with (ROOT / source).open('rb') as src, opts.out.open('xb') as dst:
            shutil.copyfileobj(src, dst)
    except OSError as exc:
        parser.error(str(exc))
    output = Path(example.rsplit(' --out ', 1)[1])
    if output.resolve() == opts.out.resolve():
        example = example.rsplit(' --out ', 1)[0] + ' --out result-' + output.name
    print(json.dumps(dict(input=str(opts.out),
                          command='servefold '+example.format(case=shlex.quote(str(opts.out))))))
    return 0
