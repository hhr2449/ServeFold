"""Draw the two paired figures from raw or aggregated CSVs. No simulation."""
import sys
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'application'))
from plot import canvas, finish, read, BLUE, TEAL, RED, INK, MUTED, RULE


def paired(root, out):
    segments = [r for r in read(root/'external/pairs.csv') if r['field']=='segment_wall_ns']
    runs = [r for r in read(root/'tables/internal_ms.csv') if r['metric']=='elapsed']
    fig = canvas(6.0, 'The strongest comparator changes the result',
        'A / B is the median of four paired time ratios. Values above 1 favor B. The two panels use different time boundaries.')
    axes = fig.subplots(1,2)
    fig.subplots_adjust(left=.198,right=.955,bottom=.19,top=.74,wspace=.78)
    parts = [(a+' → '+b+'    '+w.split()[-1],
              next(r for r in segments if (r['A'],r['B'],r['window'])==(a,b,w)))
              for a,b in [('C','P'),('P','F'),('P','S')]
              for w in ['Math B 1','Math B 185']]
    dynamic = [(name, next(r for r in runs if r['label']=='pause' and r['case']==case))
               for case,name in [('ouro','Ouro'),('chutes512','Chutes 512'),
                                 ('chutes528','Chutes 528'),('qwen512','Qwen B')]]
    for ax, rows, label in zip(axes, [parts,dynamic], ['Stable decode  /  Math B step', 'Pause accounting  /  full process']):
        ax.set_title(label, fontsize=11.5, weight='bold', loc='left', pad=14)
        ax.set_ylim(-.6,len(rows)-.4)
        ax.set_yticks(range(len(rows)), [r[0] for r in reversed(rows)])
        if ax is axes[0]:
            ax.set_xscale('log')
            ax.minorticks_off()
            ax.set_xlim(.18,1700)
            ax.set_xticks([.25,1,4,16,64,256],['0.25','1','4','16','64','256'])
        else:
            ax.set_xlim(.99,1.1)
            ax.set_xticks([1,1.02,1.04,1.06,1.08,1.10])
        ax.grid(axis='x')
        ax.axvline(1,color=INK,linewidth=1.15)
        for i, (_,r) in enumerate(reversed(rows)):
            x = float(r['ratio'])
            stable = r['stable']=='True'
            color = (TEAL if x>1 else RED) if stable else MUTED
            ax.hlines(i,1,x,lw=2.5,color=color)
            ax.scatter(x,i,s=78,facecolor=color if stable else 'white',edgecolor=color,lw=1.6,zorder=4)
            ax.annotate(f'{x:.3f}' if x<10 else f'{x:.1f}',(max(1,x),i),xytext=(9,0),
                        textcoords='offset points',va='center',fontsize=9.4,color=color,weight='bold')
    fig.text(.025,.089,'C  scalar array     P  published heap     F  product     S  heap with arithmetic sum          Pause comparison    individual offsets → interval offsets',fontsize=9.3)
    finish(fig,out,'02-baselines','Filled markers pass the paired direction and noise rule. Open markers are inconclusive. Chutes 512 and 528 use the same requests.')


def filters(root, out):
    rows = [r for r in read(root/'tables/factorial.csv') if r['window']=='fine'
            and int(r['query'])<24 and r['capacity']=='1']
    figures = read(root/'tables/factorial_summary_ms.csv')
    counts = read(root/'tables/factorial_counts.csv')
    fig = canvas(6.0, 'Filtering reduces the time saved by mixed advance',
        'FineServe, 24 original queries. Pure decode jumps, batch narrowing, cross-capacity reuse and early rejection stay enabled.')
    axes = fig.subplots(1,2)
    fig.subplots_adjust(left=.09,right=.965,bottom=.235,top=.72,wspace=.27)
    for ax, metric, title in zip(axes,['kernel_s','wall_s'],['Native kernel','Whole CLI process']):
        ax.set_title(title,loc='left',fontsize=12,pad=14,weight='bold')
        ax.grid(axis='y')
        ax.axhline(0,c=INK,lw=1)
        ax.set_xlim(-.51,1.51)
        ax.set_xticks([0,1], ['Filter off','Filter on'])
        ax.set_ylabel('Time saved per 24 queries (ms)')
        for i,col in enumerate([BLUE,TEAL]):
            desc = next(r for r in figures if r['window']=='fine' and r['subset']=='original'
                        and int(r['bound'])==i and r['metric']==metric and r['capacity']=='1')
            def total(pair,mixed):
                return 1000*sum(float(r[metric]) for r in rows if int(r['pair'])==pair
                                and int(r['mixed'])==mixed and int(r['bound'])==i)
            deltas = [total(j,0)-total(j,1) for j in (1,2,3,4)]
            aa, value = float(desc['AA']), median(deltas)
            assert abs(value-float(desc['delta']))<1e-6
            ax.fill_between([i-.33,i+.33],-aa,aa,color=RULE,alpha=.8)
            ax.scatter([i+dx for dx in (-.15,-.05,.05,.15)],deltas,s=45,color=col,edgecolor='white',zorder=3)
            ax.hlines(value,i-.24,i+.24,color=col,lw=2.5,zorder=4)
            ax.text(i,.95,f'{value:+.1f} ms',ha='center',va='top',transform=ax.get_xaxis_transform(),
                    color=col,fontsize=12,weight='bold')
            ax.text(i,.87,f'A/A ±{aa:.1f}',ha='center',va='top',transform=ax.get_xaxis_transform(),fontsize=9,color=MUTED)
        low, high = ax.get_ylim()
        ax.set_ylim(low,high+.32*(high-low))
    active = [r for r in counts if r['window']=='fine' and r['subset']=='original' and r['capacity']==r['mixed']=='1']
    a,b = sorted(active,key=lambda r:r['bound'])
    fig.text(.025,.092, f"Logical candidates    {a['logical']} → {b['logical']}         Fixed-chunk candidates    {a['fixed']} → {b['fixed']}         Physical iterations with mixed advance    {int(a['physical']):,} → {int(b['physical']):,}", fontsize=10.1,weight='bold')
    finish(fig,out,'03-filter','Dots are AB, BA, BA, AB paired differences. Lines show medians. Shading shows median absolute A/A variation around zero. Scales differ.')


if __name__=='__main__':
    root = Path(sys.argv[1])
    out = root/'figures'
    out.mkdir(exist_ok=True)
    paired(root,out)
    filters(root,out)
