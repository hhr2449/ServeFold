"""Exercise fixed-table jumps and same-time wakeup at the first decode boundary."""
from pathlib import Path
import csv
import sys
from measure import digest, launch, freeze, save
from native_tools import run, SF
from native_tables import ai, read, ref


def main(out):
    out.mkdir()
    results={}
    for name,blocks,lines in [
        ('long',64,'-1 0 16 130 0 1 101\n-1 3000000 17 96 0 1 101\n'),
        ('reenter',3,'-1 0 16 17 0 0\n-1 0 16 17 0 0\n')]:
        src=Path('inputs')/(name+'.txt')
        src.write_text(lines)
        d=out/name
        for tool in ('aisim','differential'):
            run(tool,name,d/tool,blocks,2,32,1)
        a=ai(d/'aisim')
        s=ref(d/'differential')
        for r in s:
            del r['computed']
        metrics=read(d/'differential/process.stdout')
        assert metrics['jump_steps']>0
        results[name]=dict(fixed_vs_step=True,steps=metrics['steps'],jump_steps=metrics['jump_steps'],
                           ai=a,sf=s,equal=a==s)
    for offset in (-1,0,1):
        t=10720171+offset
        d=out/f'arrive{offset}'
        src=Path('inputs')/(d.name+'.txt')
        src.write_text(f'-1 0 17 6 0 0\n-1 {t} 32 3 0 0\n')
        freeze(d,[SF,src,'code/boundaries.py'],dict(second_arrival_ns=t,pages=64,batch=2,budget=128))
        kvt=d/'input.kvt'
        launch(d,[SF,'--pack',src,kvt,1],'pack')
        launch(d,[SF,kvt,d/'reference',64,1,1,2,128,1,0,1],'reference')
        launch(d,[SF,kvt,d/'array',64,1,82,2,128,1,0,1,
                  '--reg=depth','--join=protect','--guard=gap','--width=16384'],'array')
        assert digest(d/'array.64.82.csv')==digest(d/'reference.64.1.csv')
        with (d/'array.64.82.csv').open() as f:
            rows=list(csv.DictReader(f))
        results[d.name]=dict(send=t,admit=int(rows[1]['admit']))
    save(out/'summary.json',results)


if __name__=='__main__':
    main(Path(sys.argv[1]))
