"""Render editable SVG figures from measured CSVs. No simulation."""
import csv
import json
from pathlib import Path
import sys

import matplotlib as mpl
mpl.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.ticker import FixedLocator, StrMethodFormatter

INK, MUTED, RULE = "#162D45", "#4D6477", "#DCE5E8"
TEAL, BLUE, RED = "#007E70", "#325CAA", "#BD4722"
mpl.rcParams.update({"svg.fonttype":"none", "svg.hashsalt":"servefold", "font.family":"DejaVu Sans",
    "font.size":10, "text.color":INK, "axes.labelcolor":INK, "xtick.color":MUTED, "ytick.color":MUTED,
    "axes.spines.top":False, "axes.spines.left":False, "axes.spines.right":False,
    "axes.edgecolor":RULE, "axes.axisbelow":True, "grid.color":RULE, "grid.linewidth":.8,
    "xtick.major.size":0, "ytick.major.size":0, "xtick.minor.visible":False, "ytick.minor.visible":False})


def read(file):
    with file.open() as f:
        return list(csv.DictReader(f))


def canvas(height, title, subtitle):
    f = plt.figure(figsize=(11.75, height))
    f.text(.025, 1-.42/height, title, fontsize=18, weight="bold")
    f.text(.025, 1-.70/height, subtitle, color=MUTED, fontsize=10.5)
    return f


def finish(fig, out, stem, note):
    fig.text(.025, .036, note, fontsize=9.4, color=MUTED)
    fig.savefig(out / (stem+".svg"), metadata={"Date": None})
    fig.savefig(out / (stem+".png"), dpi=130)
    plt.close(fig)


def scaling(root, out):
    rows = read(root/"scale/scale.csv")
    fig = canvas(6.2, "CPU replay cost across public workloads",
                 "One cold CLI process per point on one logical CPU. Inputs are prepared KVT1 traces.")
    axes = fig.subplots(2,3, sharey="row")
    fig.subplots_adjust(left=.092, right=.976, bottom=.145, top=.725, hspace=.24, wspace=.11)
    for j, (source, label) in enumerate([("azure","Azure Code"),("qwen","Qwen B"),("free","FreeInference")]):
        cells = [r for r in rows if r["source"] == source]
        pages = sorted({int(r["pages"]) for r in cells})
        for side, p in enumerate(pages):
            series = sorted((r for r in cells if int(r["pages"])==p),key=lambda r:int(r["n"]))
            opts = dict(color=[BLUE,TEAL][side], lw=2, ls=["-","--"][side], marker=["o","s"][side],
                        ms=5, markeredgecolor="white", markeredgewidth=.6, label=f"{p:,} pages")
            for row, (field, scale, ticks, bounds) in enumerate([
                    ("wall_s",1000,[50,100,250,500,1000],(39,1450)),
                    ("native_peak_kib",1/1024,[20,40,80,160,320],(16,460))]):
                ax = axes[row,j]
                ax.plot([x + (side-.5)*.095 for x in range(4)],
                        [float(r[field])*scale for r in series],**opts)
                ax.set(yscale="log", ylim=bounds, xlim=(-.23,3.23))
                ax.set_xticks(range(4),["1k","10k","100k",f"{int(series[-1]['n']):,}"] if row else [""]*4)
                ax.yaxis.set_major_locator(FixedLocator(ticks))
                ax.yaxis.set_major_formatter(StrMethodFormatter("{x:,.0f}"))
                ax.minorticks_off()
                ax.grid(True,axis="y")
        axes[0,j].set_title(label, weight="bold", fontsize=12, pad=31)
        axes[0,j].legend(loc="lower center",bbox_to_anchor=(.5,1), ncol=2, frameon=False,
                         fontsize=8.8, handletextpad=.4, columnspacing=1.1, borderaxespad=.28)
        axes[1,j].set_xlabel("Requests", labelpad=7)
    axes[0,0].set_ylabel("Wall time (ms)", labelpad=8)
    axes[1,0].set_ylabel("Native peak RSS (MiB)", labelpad=8)
    finish(fig,out,"01-scale","24 runs  •  Logarithmic vertical scales, categorical request counts. RSS is the native process high-water mark.")


def budget(root, out):
    data = root/"application"
    cuts = read(data/"checkpoints.csv")
    timeline = {r["job"]:r for r in read(data/"timeline.csv")}
    fig = canvas(4.55, "When can the search certify the lowest feasible page count?",
        "Qwen B development window  •  10,000 requests  •  Four workers  •  Fixed TTFT and drain limits")
    left,right = fig.subplots(1,2, gridspec_kw={"width_ratios":[1,1.15]})
    fig.subplots_adjust(left=.193, right=.977, bottom=.26, top=.698, wspace=.16)
    names = ("coarse","primary","ask")
    left.set_title("Time to certify (seconds)",fontsize=11,weight="bold",pad=12)
    left.set(xscale="log",xlim=(.026,5.6),ylim=(-.52,2.52))
    left.set_xticks([.05,.1,.3,1,3],["0.05","0.1","0.3","1","3"])
    left.minorticks_off()
    left.grid(axis="x")
    left.set_yticks([2,1,0],["12 · search","1,280 · search","1,280 · ask"])
    left.tick_params(axis="y",pad=10)
    right.set(xlim=(-.5,3.5),ylim=(-.52,2.52))
    right.set_xticks(range(4),["1 s","10 s","60 s","300 s"])
    right.set_yticks([])
    right.set_title("Confirmed pages by budget",fontsize=11,weight="bold",pad=12)
    for y,name in zip([2,1,0],names):
        r = timeline[name]
        x = float(r["proof_s"])
        color = BLUE if name=="coarse" else TEAL
        left.hlines(y,.026,x,color=color,lw=2)
        left.scatter(x,y,s=60,color=color,zorder=3)
        left.annotate(f"{x:.3f}",(x,y),xytext=(0,10),textcoords="offset points",ha="center",weight="bold")
        for i,entry in enumerate(e for e in cuts if e["job"]==name):
            certified = entry["confirmed_pages"]
            label = f"{int(certified):,}" if certified else "Pending"
            bg = ("#E8EFFA" if name=="coarse" else "#E3F2EE") if certified else "#FDEEE8"
            right.add_patch(plt.Rectangle((i-.47,y-.40),.94,.8,fc=bg,ec="none"))
            right.text(i,y,label,ha="center",va="center",weight="bold",color=color if certified else RED)
    pending = next(c["pending_earlier"] for c in cuts if c["job"]=="primary" and c["budget_s"]=="1")
    fig.text(.025,.106,f"At one second, the full search still has {pending} higher-priority candidates to resolve.",fontsize=10.3)
    finish(fig,out,"04-budget","Time starts at CLI execution after import. Certification requires all cheaper and earlier tied candidates to be resolved.")


def transfer(root, out):
    data = root/"application"
    rows = [r for r in read(data/"validation.csv") if r["views"]]
    limits = json.loads((data/"target.json").read_text())["limits_ns"]
    fig = canvas(4.65,"The three frozen choices miss both targets in the next window",
        "Qwen B  •  10,000 requests per window  •  Independent cold caches  •  Original development limits")
    ax = fig.subplots(1,3,gridspec_kw={"width_ratios":[.73,1,1]})
    fig.subplots_adjust(left=.187,right=.975,top=.675,bottom=.26,wspace=.2)
    ids = [2682,2560,322]
    for i,a in enumerate(ax):
        a.set_ylim(-.48,2.48)
        a.set_yticks([])
        a.grid(axis="x")
        if not i:
            a.set_xlim(0,11200)
            a.set_xticks([0,4000,8000],["0","4k","8k"])
            a.set_yticks([2,1,0],["Default · 8","12 · 480","32 · 1,280 · 10,240"])
            a.tick_params(axis="y",pad=10)
            a.set_title("KV pages",fontsize=11,weight="bold",pad=14)
        else:
            field = ["","p90_ttft_ns","drain_ns"][i]
            cap = limits[field]/1e9
            a.set(xlim=(0,39))
            a.set_xticks([0,10,20,30])
            a.axvline(cap,c=MUTED,linestyle="--",lw=1.3)
            label = "p90 TTFT" if i==1 else "Drain"
            a.set_title(f"{label} (s)  ≤  {cap:.3f}", fontsize=11,weight="bold",pad=14)
        for y,k in zip([2,1,0],ids):
            dev, later = [r for r in rows if int(r["ordinal"])==k]
            if i==0:
                p = int(dev["pages"])
                a.barh(y,p,height=.35,color=BLUE)
                a.annotate(f"{p:,}",(p,y),xytext=(3,0),textcoords="offset points",va="center",fontsize=9.5)
            else:
                x1, x2 = float(dev[field])/1e9, float(later[field])/1e9
                a.hlines(y,x1,x2,color="#AABBC4",lw=2)
                for x,color,marker in [(x1,TEAL,"o"),(x2,RED,"D")]:
                    a.scatter(x,y,marker=marker,s=47,color=color,zorder=3)
                    a.annotate(f"{x:.2f}",(x,y),xytext=(0,10),textcoords="offset points",
                               bbox=dict(facecolor="white",edgecolor="none",pad=.5),
                               ha="center",color=color,weight="bold",fontsize=9.4)
    handles = [plt.Line2D([],[],marker=m,color=c,lw=0,ms=7) for m,c in [("o",TEAL),("D",RED)]]
    fig.legend(handles,["Development","Next window"],loc="lower center",bbox_to_anchor=(.61,.069),
               ncol=2,frameon=False,handletextpad=.4)
    finish(fig,out,"05-transfer","Row labels show the grid sizes selecting each configuration. Dashed lines show the limits set to 105% of the development default.")


if __name__ == "__main__":
    root = Path(sys.argv[1])
    out = root/"figures"
    out.mkdir(exist_ok=True)
    scaling(root,out)
    budget(root,out)
    transfer(root,out)
