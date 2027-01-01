"""Three small two-turn AgentX inputs. Capture external controls or use saved native receipts."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from four import MODEL, request
from delivery24 import (MENU, SEMANTICS, answer, base_job, need, replay_view, requests_view,
                        save, settings, sha)
from agent_pd import replay

SPEC = dict(base=SEMANTICS, menu={k:settings(*v) for k,v in MENU.items()})


def inputs(x):
    prefix = list(range(x // 64))
    tree = dict(id=f'sample-{x}', models=[MODEL], block_size=64, hash_id_scope='local',
                requests=[request(0., prefix, 2, .032), request(.034, prefix+[len(prefix)], 4, .025)])
    return tree, (json.dumps(tree, separators=(',',':'))+'\n').encode()


def capture(folder):
    from aisim import _runtime
    folder.mkdir()
    for x in (3072,3136,6208):
        tree, raw = inputs(x)
        source = folder / f'{x}.jsonl'
        source.write_bytes(raw)
        for k, v in SPEC['menu'].items():
            job = replay(SEMANTICS | v, source, True, True)
            result = json.loads(_runtime.run_replay_json(json.dumps(job)))
            reply = {f:result[f] for f in ('num_requests','completed_requests','per_request','agentic_play_outcomes')}
            for row in reply['per_request']:
                del row['uuid']
            save(folder / f'{x}.{k}.json', reply)


def run(lib, source, target):
    sys.path.insert(0, str(lib / 'python'))
    import servefold
    target.mkdir()
    for x in (3072,3136,6208):
        tree, raw = inputs(x)
        need(raw == (source / f'{x}.jsonl').read_bytes(), 'changed input')
        meta = dict(sha256=sha(raw), play=tree['id'])
        base = base_job(tree, SEMANTICS)
        plan = dict(schema='ServeFold.batch24/1', base=base,
                    candidates=[dict(name=k,set=v) for k,v in SPEC['menu'].items()])
        dest = target / str(x)
        need(servefold.batch24(plan, dest, implementation='fast')['status'] == 'complete', 'batch incomplete')
        ref, local = {}, {}
        for k, (q,w) in MENU.items():
            data = json.loads((source / f'{x}.{k}.json').read_bytes())
            ref[k] = replay_view(data, play=tree['id'])
            local[k] = requests_view(dest / 'arms' / k, base['requests'])
            first, second = (ref[k]['outer:'+str(i)] for i in range(2))
            expected = ((x+q-1)//q + 7)*8000000 + 2000000 + ((x+64)//16)*w
            need(second['arrival'] == first['finish']+2000000 and second['p_reuse'] == x
                 and second['p_work'] == 64 and second['finish'] == expected, 'timing contract changed')
        a, b = answer(meta, SPEC, local), answer(meta, SPEC, ref)
        save(target / f'{x}.json', dict(sf=a, aisim=b))
        need(a == b and all(c['passed'] == 2 for c in a['cells'].values()), 'different results')
        print(x, a['winners'], {k:v['drain_ns'] for k,v in a['cells'].items()})


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('cases', type=Path)
    p.add_argument('--capture', action='store_true')
    p.add_argument('--libexec', type=Path)
    p.add_argument('--out', type=Path)
    a = p.parse_args()
    if a.capture:
        capture(a.cases.resolve())
    else:
        if not a.libexec or not a.out:
            p.error('supply --libexec and --out to compare the saved receipts')
        run(a.libexec.resolve(), a.cases.resolve(), a.out.resolve())
