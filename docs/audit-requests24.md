# Audit a deployment choice across observation levels

Run in a fresh directory with an installed prefix named `sf`. This case needs the D17 full-hit timestamp convention and matching study24 projection. The plan contains four executable deployments and one diagnostic that intentionally fails. The SDK exposes the partial result directly.

```sh
P="$PWD/sf/libexec/servefold"
cp "$P/examples/audit24/branch-study.json" study.json
sf/bin/python -IB - <<'PY'
import json
import servefold as sf
from pathlib import Path
plan = json.loads(Path("study.json").read_bytes())
batch = sf.batch24(plan, "jobs", implementation="fast")
print(batch["status"], batch["completed"], batch["failed"])
for percent in (62, 63):
    decision = sf.pick24("jobs", f"pick{percent}.json", percent=percent)
    print(percent, decision["need"], decision["status"], decision["choice"])
print(sf.replay24("jobs", "detail", selection="pick62.json")["status"])
PY
sf/bin/python -IB "$P/python/audit_requests24.py" --full detail/full \
    --requests jobs/arms/choice --export projection.json
sf/bin/servefold inspect24 jobs --arm choice --id 重试 --attempt 0
sf/bin/servefold inspect24 jobs --arm choice --id 不可达
```

The plan has eight users. Each needs a first token within 20 ns and a successful terminal response within 22 ns of initial dispatch. A cancelled request still counts, as does its child that could never start. That child has no arrival to freeze, so the frozen diagnostic alone fails. A failed live deployment instead makes the decision incomplete.

|Deployment|P + D|Pass|Drain in ns|Attempts|
|---|---:|---:|---:|---:|
|extra|4|5|100|7|
|base|3|4|114|8|
|choice|3|5|112|8|
|quicker|3|5|100|7|

At 62% the requirement rounds up to five. Three workers suffice. The tie on workers and pass count goes to the earlier candidate, choice, despite its later drain. At 63% the requirement rises to six and no deployment qualifies.

In choice, the request named 重试 has logical index 6. Its first attempt is dispatch 5. It finishes at 85 ns, two ns over its model deadline. Dispatch 6 succeeds at 93 ns. The final user needs a 16-position P computation. D already holds the page. Reservation, start, readiness and first D grant all occur at 109 ns. No packet arrives, so received_ns stays at -1. The token is delivered at 112 ns.

The standard-library checker reads the complete event tables independently. It joins dispatches, physical terminals, source ownership, commands, grants and reservations. It compares the 31 attempt fields, selected-worker observations, drain totals, common workflow and billing tables and summary fields. Version and source must match. If both runs use the same implementation, the native digest must also match. The full audit can be projected by itself with `--full detail/full --export another.json`. Export uses a new path. Keep the original batch and its receipts to reproduce the choice.


The --full input specifies the observation level. A full recording can still have per-frame ownership checks disabled. The standalone projection compares the recorded results in either case. To verify a selected replay with the ownership audit enabled, follow [the study check](audit-study24.md) and pass --detail.
