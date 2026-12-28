"""Continue a completed two-window plan. All thresholds and candidates stay fixed."""
from fractions import Fraction
from plan import build, prepare, root
import csv, json, subprocess, sys
from pathlib import Path


def cover(sets, pages, limit):
    # Each candidate covers some feasible windows within a relative page cap.
    # Duplicate masks are interchangeable. Keep their first ordinal.
    masks = {}
    for j, size in enumerate(pages):
        mask = sum(1 << i for i, ok in enumerate(sets)
                   if j in ok and size <= limit * pages[min(ok)])
        if mask:
            masks.setdefault(mask, j)
    answer = {0: ()}
    for mask, j in masks.items():
        for reached, items in list(answer.items()):
            key = reached | mask
            alt = items + (j,)
            if key not in answer or (len(alt), alt) < (len(answer[key]), answer[key]):
                answer[key] = alt
    return answer[(1 << len(sets)) - 1]


def analyze(files, limits):
    records = []
    valid = []
    joint = None
    for i, path in enumerate(files):
        with path.open() as f:
            rows = sorted(csv.DictReader(f), key=lambda r: int(r['ordinal']))
        assert len(rows) == 1024 and all(r['status'] == 'complete' and r['done'] == '10000' for r in rows)
        sizes = [int(r['pages']) for r in rows]
        ok = {j for j, r in enumerate(rows) if int(r['p90_ttft_ns']) <= limits['ttft']
              and int(r['drain_ns']) <= limits['drain']}
        prior = min(joint) if joint else None
        records.append(dict(first=40001+i*10000, feasible=len(ok), best=min(ok, default=None),
                            original_pass=104 in ok, prior=prior,
                            prior_pass=prior in ok if prior is not None else None))
        joint = ok if joint is None else joint & ok
        if ok:
            valid.append(ok)
    common = set.intersection(*valid)
    frontier = []
    ratios = {Fraction(sizes[j], sizes[min(ok)]) for ok in valid for j in ok}
    for ratio in sorted(ratios):
        chosen = cover(valid, sizes, ratio)
        if not frontier or len(chosen) < len(frontier[-1]['ordinals']):
            frontier.append(dict(ratio=str(ratio), ordinals=chosen))
    return dict(windows=records, joint_feasible_only=min(common, default=None),
                frontier=frontier, within_15_percent=cover(valid, sizes, Fraction(115, 100)))


def main(source, first, out):
    assert prepare.digest(source) == '68e3f98e2d601d60d0abf4b89bc8a3654372abab7b1cde6373a13d0054379d59'
    with (first/'events.jsonl').open() as f:
        events = {r['key']: r for r in map(json.loads, f)}
    assert events['chosen']['cell']['ordinal'] == 104
    files = [first/(name+'-exact')/'surface.csv' for name in ('dev', 'next')]
    out.mkdir()
    with (out/'windows.jsonl').open('w') as log:
        def record(key, **values):
            print(json.dumps(dict(key=key, **values)), file=log, flush=True)
        for index in range(2, 13):
            name = f'window-{index}'
            trace = build(name, 40000+index*10000, source, out, record)
            dest = out/name
            subprocess.run([root/'servefold', 'search', trace, '--engine', 'exact',
                            '--out', dest, '--grid', first/'grid.json'], check=True, stdout=log)
            files.append(dest/'surface.csv')
    result = analyze(files, events['freeze'])
    (out/'coverage.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == '__main__':
    main(*map(Path, sys.argv[1:]))
