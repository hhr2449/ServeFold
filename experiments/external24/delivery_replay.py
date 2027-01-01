"""Rebuild an individual candidate from its AgentX input and compare full native audit to delivery."""
import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
from delivery24 import answer, base_job, need, save, sha, requests_view, choose_together, native_menu
from pdcompare24 import servefold as full_view


def combined_choice(root, index, spec):
    folder = root / 'choose' / 'sf'
    total = {k:dict(requests=0, passed=0, sum_drain_ns=0) for k in spec['menu']}
    for meta in index:
        name = str(meta['row'])
        need(sha((root/'inputs'/(name+'.jsonl')).read_bytes()) == meta['sha256'], 'changed input '+name)
        obj = json.loads((folder/name/'answer.json').read_bytes())
        need(obj['input'] == meta and obj['base'] == spec['base'] and
             obj.get('wire_clock') == spec.get('wire_clock'), 'mixed study '+name)
        for k,v in total.items():
            cell = obj['cells'][k]
            need(cell['settings'] == spec['menu'][k], 'candidate changed '+k)
            rows = cell['rows']
            v['requests'] += len(rows)
            v['passed'] += sum(r['passed'] for r in rows)
            v['sum_drain_ns'] += max(r['finish'] for r in rows)
    choice = choose_together(spec,index,total)
    need(choice == json.loads((folder/'choice.json').read_bytes()), 'combined totals changed')
    return choice['winners']


def replay(lib, root, row, out, arm=None):
    sys.path.insert(0, str(lib / 'python'))
    import servefold
    ledger = json.loads((root / 'timing.json').read_bytes())
    need(ledger['bundle'] == sha((lib / 'bundle.json').read_bytes()), 'different installation')
    folder = root / 'choose'
    dest = folder / 'sf' / str(row)
    spec = json.loads((folder / 'spec.json').read_bytes())
    saved = json.loads((dest / 'answer.json').read_bytes())
    index = json.loads((root/'inputs/index.json').read_bytes())
    meta, = [item for item in index if item['row'] == row]
    source = (root / f'inputs/{row}.jsonl').read_bytes()
    need(sha(source) == meta['sha256'], 'input changed')
    tree = json.loads(source)
    need(tree['id'] == meta['play'], 'play changed')
    base = base_job(tree, spec['base'])
    table = {}
    menu = native_menu(spec)
    for k, settings in menu.items():
        path = dest / 'native' / 'arms' / k
        config = (path / 'config.json').read_bytes()
        report = json.loads((path / 'summary.json').read_bytes())
        need(report['config_sha256'] == sha(config) and json.loads(config) == base | settings,
             'different native input ' + k)
        table[k] = requests_view(path, base['requests'])
    need(answer(meta, spec, table) == saved, 'answers or ranking changed')
    winners = combined_choice(root,index,spec) if spec.get('combined') else saved['winners']
    if arm is None:
        arm = winners[0]
    cfg = dict(base | menu[arm], observability='full', audit=True)
    result = servefold.replay24(dest / 'native', out, arm=arm)
    need(result['status'] == 'matched', 'replay differs from requests ledger')
    audit = out / 'full'
    config = (audit / 'config.json').read_bytes()
    need(json.loads(config) == cfg, 'unexpected audit config')
    full = full_view(audit, cfg['requests'])
    for u in cfg['requests']:
        full[u['id']].update(prompt=u['p'], output=u['d'])  # full_view checks actual terminal output
    projected = answer(meta, spec, {arm:full})['cells'][arm]
    need(projected == saved['cells'][arm], 'full audit changes the delivered candidate')
    proof = dict(input=meta, arm=arm, winners=winners, compared=len(full), equal=True,
                 source_answer_sha256=sha((dest/'answer.json').read_bytes()),
                 audit_config_sha256=sha(config), batch_sha256=result['batch_sha256'], bundle=ledger['bundle'])
    save(out.with_name(out.name+'.proof.json'), proof)
    print(json.dumps(proof))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('libexec', type=Path)
    p.add_argument('root', type=Path)
    p.add_argument('row', type=int)
    p.add_argument('out', type=Path)
    p.add_argument('--arm')
    a = p.parse_args()
    replay(a.libexec.resolve(), a.root.resolve(), a.row, a.out.resolve(), a.arm)
