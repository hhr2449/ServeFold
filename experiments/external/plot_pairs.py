"""Redraw the paired elapsed-time ratios from the aggregate table, as editable SVG."""
from collections import defaultdict
import csv
from html import escape
from math import log2
from pathlib import Path
import sys

root=Path(sys.argv[1])
rows=defaultdict(dict)
with (root/'pairs.csv').open() as f:
    for row in csv.DictReader(f):
        rows[row['window'], row['A'],row['B']][row['field']]=row
ink='#132e40'
mute='#495f6b'
teal='#007466'
orange='#ae471b'
labels={'polaris0001_0':'POLARIS 1','polaris1000_0':'POLARIS 1000','private1':'Math B 1 · 512',
        'private185':'Math B 185 · 512'}
parts=['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1360 875" width="1360" height="875">',
       '<title>Paired elapsed time ratios</title>',
       '<rect width="1360" height="875" fill="#ffffff"/>',
       '<style>text {font-family: "DejaVu Sans",Arial,sans-serif;font-variant-numeric:tabular-nums}</style>']


def text(x,y,value,size=16,weight=400,fill=ink,anchor='start'):
    parts.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
                 f'fill="{fill}" text-anchor="{anchor}">{escape(str(value))}</text>')


def line(x,y,x2,y2,color,w=1):
    parts.append(f'<path d="M{x} {y}L{x2} {y2}" stroke="{color}" stroke-width="{w}" fill="none"/>')


def xx(ratio):
    return round(390+(log2(ratio)+2)*57,1)


def mark(x,y,value,segment,stable):
    color=orange if value<1 else teal
    fill=color if stable else '#ffffff'
    if segment:
        shape=f'path d="M{x} {y-6}l6 6 -6 6 -6 -6Z"'
    else:
        shape=f'circle cx="{x}" cy="{y}" r="5"'
    parts.append(f'<{shape} stroke="{color}" stroke-width="2" fill="{fill}"/>')


text(36,43,'Paired elapsed time at equal output',28,700)
text(36,73,'Median of four A / B ratios per row. Values above 1 favor B. Each row is a separate experiment.',16,400,mute)
mark(43,104,2,False,True)
text(58,110,'Process wall time',15)
mark(256,104,2,True,True)
text(270,110,'Decode segment',15)
mark(468,104,2,False,False)
text(483,110,'Open symbols miss the direction or noise criterion',15)
text(36,153,'Input window',16,700)
text(223,153,'A  →  B',16,700)
text(1140,153,'Process',16,700,ink,'end')
text(1317,153,'Segment',16,700,ink,'end')
for ratio in [0.25,0.5,1,2,4,8,16,32,64,128,256,512]:
    x=xx(ratio)
    text(x,153,f'{ratio:g}',13,600,mute,'middle')
    line(x,164,x,750,'#8ea4ac' if ratio==1 else '#e3e9ec',2 if ratio==1 else 1)
for idx,((case,a,b),vals) in enumerate(rows.items()):
    y=214+idx*43+(44 if idx>=6 else 0)
    if idx in (0,6):
        title='REPLAY AND SELECTION' if idx==0 else 'STABLE DECODE   /   2,048 REQUESTS PER WINDOW'
        parts.append(f'<rect x="26" y="{y-49}" width="1308" height="29" fill="#edf2f5"/>')
        text(36,y-29,title,13,700,mute)
    text(36,y+6,labels.get(case,case),15)
    text(223,y+6,f'{a} → {b}',15,600)
    for field,xnum,off in [('wall_ns',1140,-6),('segment_wall_ns',1317,7)]:
        if field not in vals:
            text(xnum,y+6,'—',15,400,mute,'end')
            continue
        raw=vals[field]
        r=float(raw['ratio'])
        yy=y+(off if idx>=6 else 0)
        color=teal if r>=1 else orange
        line(xx(1),yy,xx(r),yy,color,1.6)
        mark(xx(r),yy,r,off>0,raw['stable']=='True')
        text(xnum,y+6,f'{r:.2f}×',16,600 if raw['stable']=='True' else 400,color,'end')
line(35,757,1326,757,'#cad8dd')
text(36,785,'AISim uses native Rust Replay. BLIS-core uses the upstream scheduler with a custom client and clock.',15,400,mute)
text(36,811,'F0 uses a fixed table with prefix caching disabled. FH changes anonymous page recycling. F retains the release policy.',15,400,mute)
text(36,837,'C updates the array each round. P ports the public finish heap. S adds arithmetic summation. F includes demand paging.',15,400,mute)
text(36,861,'One WSL logical CPU. Each case uses AB, BA, BA, AB and two AA noise pairs. Ratios across rows cannot be multiplied.',14,400,mute)
parts.append('</svg>')
(root/'paired.svg').write_text('\n'.join(parts)+'\n')
