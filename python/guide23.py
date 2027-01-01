"""Find an installed study or start with a local, editable two-policy example."""
import argparse
import shlex
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def cli(argv):
    p = argparse.ArgumentParser(prog="servefold guide23",description=__doc__,allow_abbrev=False)
    p.add_argument("--copy",type=Path,metavar="NEW_DIR",help="copy the CSV and JSON for a three-window experiment")
    args = p.parse_args(argv)
    sample = ROOT/"examples/experiment23"
    if args.copy is not None:
        sample = args.copy
        sample.mkdir(parents=True)
        for name in ("inflight.csv","inflight.json"):
            shutil.copyfile(ROOT/"examples/experiment23"/name,sample/name)
    launcher=ROOT.parents[1]/"bin/servefold" if ROOT.parent.name=="libexec" else ROOT/"servefold"
    cmd=shlex.quote(str(launcher))
    print(f"""ServeFold   |   Pick a study · 任务导航
Resources   {ROOT}
Guide       {ROOT / "docs/tasks23.md"}

  0  live24        Route and schedule with parent completion and shared transfers.
     inspect24     Check release bounds and physical receipts. See {ROOT / "docs/support24.md"}.
     {cmd} live24 --config {shlex.quote(str(ROOT/"examples/live24/feedback.json"))} --out feedback
     {cmd} inspect24 feedback --arm live --id join
  1  experiment    Choose a replica policy, then score later cold windows.
     diagnose23    Inspect one person and the queue. Fixed routes are controls.
     limits23      Bound joint passes for external arrivals with fixed budgets.
  2  j1            Use parent completion and tool delays to release children.
                   Frozen arrival times cannot capture this feedback.
     check-tree23 Check a replay before trusting the release order.
     slo-tree23   Compare live and frozen decisions under two deadlines.
     recover-tree23  Recheck trusted KVT1 controls and replay changed actions.
  3  j2            Compare independent links and shared transfers. Read service.csv.
  4  budget23      Use --decide before measurement. --explain reveals both arms.
     fitclock23   Inspect device compatibility with --inspect and --environment.
  5  workflow23    Start with packed lengths. Full WEKA or POLARIS needs PyArrow.
     tree-workflow23  Change one packed sample after matching both baseline tables.
     cohort23      Audit existing POLARIS steps. Use --lock to isolate later steps.
  6  research      Open a legacy V22 study. See {ROOT / "docs/public-source.md"}.
  7  sweep23       Search static round-robin pools with a mean first-token limit.
     frontier23    Re-score delivered rows at all limits. Missing cells can leave a gap.

First study · 在新的工作目录执行
  {cmd} experiment --config {shlex.quote(str(sample.resolve()/"inflight.json"))} --out trial > trial.json
  {cmd} diagnose23 trial --window 1 --off compute --on reuse --source-row 5 --out why
  Open trial/report.html and why/report.html.
  Edit a copy with {cmd} guide23 --copy my-study. Keep request IDs and row numbers aligned.

Grouped lengths · 每行一组，Python 3.11+
  {cmd} workflow23 packed {shlex.quote(str(ROOT/"experiments/workflow22/packed23.jsonl"))} groups --count 4 --lanes 2 --slo 250 23000 --cell 2,least,512,8,256 --cell 2,kv,512,8,256 --graph23""")
