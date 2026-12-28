"""C28 local study commits. One writer per output directory."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from uuid import uuid4
import csv
import json
import platform
import subprocess
import sys

SCHEMA = "ServeFold.study/28"
HERE = Path(__file__).resolve().parent


def seal(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def driver(api):
    files = sorted(HERE.glob("*.py"))
    files += [api.ROOT / "C22.json", api.ROOT / "C22.sum"]
    hashes = {p.name:api.digest(p) for p in files}
    listed = {name:key for key,name in
              (r.split(" *",1) for r in (api.ROOT/"C22.sum").read_text(encoding="utf-8").splitlines())}
    required = {n for n in listed if Path(n).parent==Path("examples/v21") and n.endswith(".py")}
    if required!={p.relative_to(api.ROOT).as_posix() for p in files[:-2]}:
        raise ValueError("incomplete or mixed C28 SDK inventory")
    for path in files[:-1]:
        name = path.relative_to(api.ROOT).as_posix()
        if listed.get(name)!=hashes[path.name]:
            raise ValueError(f"changed or unlisted SDK source {name}")
    return hashes


def commit(api, root, m):
    m.pop("snapshot_sha256", None)
    m["snapshot_sha256"] = seal(m)
    api.save_progress(root, m)


def check_manifest(api, root, m, *, projecting=False):
    if m.get("schema") != SCHEMA:
        raise ValueError("C28 resume requires a C28 manifest. Read prior releases with their original SDK")
    if seal({k:v for k,v in m.items() if k!="snapshot_sha256"}) != m["snapshot_sha256"]:
        raise ValueError("manifest is not the committed snapshot")
    if not m.get("package_id") or api.digest(api.ROOT/"C22.json")!=m["release"]["C22.json"]:
        raise ValueError("use the C28 installation that owns this study")
    version = api.read_json(api.ROOT/"C22.json")
    if driver(api)!=m["release"] or any(m[k]!=version[k] for k in
                                        ("package_id","parent","extensions")):
        raise ValueError("different SDK, package or extension set")
    executable = "bin/"+api.BINARY.name
    if version["artifacts"] and version["artifacts"][executable]!=m["binary_sha256"]:
        raise ValueError("the committed binary differs from the published program")
    if api.digest(root/"original.json") != m["original_sha256"]:
        raise ValueError("changed original configuration")
    if api.digest(root/"study.json") != m["study_sha256"]:
        raise ValueError("changed frozen configuration")
    if {p.name:api.digest(p) for p in (root/"inputs").iterdir()} != m["inputs"]:
        raise ValueError("frozen assets, plugins or clock tables changed")
    frozen = api.read_json(root/"study.json")
    runs = frozen["runs"]
    if "locked06" in frozen.get("provenance",{}) or "locked_launch" in m or projecting or "cut_group" in m:
        if m.get("locked_launch") not in ("independent","group"):
            raise ValueError("missing locked launch type")
        if m["locked_launch"]!="group" and (projecting or "cut_group" in m):
            raise ValueError("independent jobs cannot become a grouped invocation")
    if not m["jobs"].keys() <= runs.keys():
        raise ValueError("manifest has a cell outside the frozen plan")
    for label, job in m["jobs"].items():
        if job["study_id"] != m["study_id"] or job["argv"] != argv_for(api,label,runs[label]):
            raise ValueError(f"foreign cell or changed command {label}")
    if "cut_group" in m:
        import cut_group
        import recover06
        cut_group.check_group(api,root,m)
        recover06.check(api,root,m,projected=True)
    elif projecting:
        import recover06
        if m["jobs"] or m["complete"] or m["reports"]:
            raise ValueError("unexpected jobs or reports in a pending projection")
        recover06.check(api,root,m,projected=False)
    elif "native_success" in m or "native_failure" in m or (root/"same-cut-launch.json").exists() or any(
            "argv_role" in job for job in m["jobs"].values()):
        raise ValueError("uncommitted same-cut attempt, do not resume as individual cells")
    if m["complete"]:
        if (m["jobs"].keys() != runs.keys() or "summary.csv" not in m["reports"]
                or any(j["state"]!="done" or j["exit"]!=0 for j in m["jobs"].values())):
            raise ValueError("partial study marked complete")
        for name, key in m["reports"].items():
            if api.digest(root/name) != key:
                raise ValueError(f"changed derived report {name}")


def outputs(api, root, label):
    files = [root/(label+ext) for ext in (".stdout", ".stderr")]
    files.extend(p for p in (root/"results"/label).rglob("*") if p.is_file())
    return {p.relative_to(root).as_posix():api.digest(p) for p in files}


def argv_for(api, label, cfg):
    return [*api.command(cfg), "--out", "results/" + label]


def clock_name(cfg):
    return cfg.get("clock") or ("position" if cfg.get("steps") else "native-position")


def verify_cut(api, target, cfg):
    rows = list(api.rows(target,"replay"))
    method = "shared_prefix" if cfg.get("share_prefix") else (
             "native_fork" if cfg["branch"]=="fork" else "full_replay")
    parts = list(api.rows(target,"prefix"))
    sizes = {r["file"]:int(r["bytes"]) for r in parts}
    if (len(parts)!=len(sizes) or "cut.txt" not in sizes or
            [r["arm"] for r in rows]!=["base","changed"]):
        raise ValueError("incomplete replay or prefix index")
    for name,n in sizes.items():
        if Path(name).name != name or n<0 or (target/"base"/name).stat().st_size<n:
            raise ValueError(f"invalid prefix {name}")
    for row in rows:
        if (row["method"]!=method or int(row["files"])!=len(parts)
                or int(row["bytes"])!=sum(sizes.values())
                or int(row["id"])!=cfg["target"][0] or int(row["attempt"])!=cfg.get("attempt",0)):
            raise ValueError("branch method, target or prefix length changed")
    base = (target/"base"/"cut.txt").read_bytes()
    tail = api.part_file(target/"changed","cut").with_suffix(".txt").read_bytes()
    if len(base)!=sizes["cut.txt"] or base!=tail:
        raise ValueError("fork checkpoints disagree")
    pending = base.split(b"\n",1)[0].split()
    for r in rows:
        expected = [b"pending", *(r[k].encode("ascii") for k in ("id","attempt","dispatch_id","at_ns"))]
        if pending != expected:
            raise ValueError("pending attempt differs from replay dispatch")
    return int(rows[0]["dispatch_id"]),cfg["target"][0],cfg.get("attempt",0)


def check_cell(api, root, m, label, cfg):
    job = m["jobs"].get(label)
    if not job or job["state"] != "done" or job["exit"] != 0:
        raise ValueError(f"unfinished cell {label}")
    if job["study_id"] != m["study_id"] or job["argv"] != argv_for(api,label,cfg):
        raise ValueError(f"foreign cell or changed command {label}")
    if outputs(api,root,label) != job["outputs"]:
        raise ValueError(f"missing, extra or changed output in {label}")


def verify_charges(table,rate):
    """Every detailed D batch pays for all granted positions, including rollback."""
    batches = {}
    for row in table("rounds"):
        if row["stage"]=="D":
            start = int(row["start_ns"])
            batches[row["round"]] = (row["worker"],start,start+int(row["ns"]))
    verified = drafted = 0
    for bill in table("verification"):
        clock = bill["d"],int(bill["start_ns"]),int(bill["end_ns"])
        work = int(bill["drafted"])
        draft = int(bill["draft_ns"])
        target = int(bill["target_ns"])
        if (batches.pop(bill["round"],None)!=clock or draft!=rate*work or target<=0
                or clock[2]-clock[1]!=draft+target):
            raise ValueError("inconsistent verification charge")
        verified += int(bill["verified"])
        drafted += work
    if batches:
        raise ValueError("missing decode charge")
    for row in table("generation"):
        verified -= int(row["verified"])
        drafted -= int(row["drafted"])
    if verified or drafted:
        raise ValueError("incomplete generation charge")


def verify_return(api, root, label, cfg):
    """Check enough native invariants to avoid committing a header-only or partial arm."""
    with (root/(label+".stdout")).open(encoding="utf-8", newline="") as f:
        summary = list(csv.DictReader(f))
    arms = ["base","changed"] if cfg.get("branch") else ["single"]
    if [r.get("arm") for r in summary] != arms:
        raise ValueError(f"{label} returned an incomplete arm set")
    if any(None in r or not r.get("cancelled") for r in summary):
        raise ValueError(f"{label} returned a partial native summary")
    target = verify_cut(api,root/"results"/label,cfg) if cfg.get("branch") else None
    rules = (root/cfg["rules"]).read_text(encoding="utf-8").splitlines()
    targets = [tuple(map(int,line.split()[1:5])) for line in rules if line.split()[:1]==["slo"]]
    from outcomes import check_outcomes
    # pd17::System::configure reads seven whitespace-separated header fields.
    from itertools import islice
    with (root/cfg["cluster"]).open(encoding="utf-8") as cluster:
        mode, = islice((word for line in cluster for word in line.split()),6,7)
    _,period,delay = cfg.get("online",("builtin",0,0))
    routing = (mode,int(period),int(delay))
    for row in summary:
        arm = root/"results"/label
        if row["arm"] != "single":
            arm /= row["arm"]
        shared = row["arm"]=="changed" and cfg.get("share_prefix",False)
        if (arm/"suffix").is_dir() != shared:
            raise ValueError(f"{label} wrong output layout")
        flow = list(api.rows(arm,"flow_summary"))
        if len(flow)!=1 or flow[0]["drained_ns"]!=row["drained_ns"]:
            raise ValueError(f"{label} missing or inconsistent flow summary")
        counts = flow[0]
        if row["arm"] == "single":
            # rows() treats absent optional tables as empty. These files are
            # always opened by PdLog or the requested physical backend.
            required = ["commands", "reservations", "moves", "migration_hits"]
            if cfg.get("share_links"):
                required.append("slices")
            if cfg.get("wire_routes"):
                required.append("wire")
            if not cfg.get("select_output"):
                required.append("resources")
            for name in required:
                with api.part_file(arm,name).open("rb") as src:
                    if not src.readline().endswith(b"\n"):
                        raise ValueError(f"{label}: incomplete {name}.csv header")
                    if name=="resources" and int(counts["dispatches"]) and not src.read(1):
                        raise ValueError(f"{label}: missing resource snapshots")
                    src.seek(-1,2)
                    if src.read(1)!=b"\n":
                        raise ValueError(f"{label}: incomplete final {name}.csv row")

        def table(name):
            if not api.part_file(arm,name).is_file():
                raise ValueError(f"{label} missing {name}")
            return api.rows(arm,name)

        overrides = check_outcomes(table,int(counts["dispatches"]),bool(cfg.get("steps")),target,routing=routing)
        expected = []
        if cfg.get("target") is not None and row["arm"]!="base":
            logical,worker = cfg["target"]
            expected.append((logical,cfg.get("attempt",0),worker))
        if overrides!=expected:
            raise ValueError(f"{label} {row['arm']}: expected overrides {expected}, got {overrides}")
        if cfg.get("steps"):
            execution = list(api.rows(arm,"execution"))
            if len(execution)!=1 or execution[0]["requested"]!=cfg["execution"]:
                raise ValueError(f"{label} wrong execution mode")
            if not cfg.get("select_output"):
                verify_charges(table,int(execution[0]["draft_token_ns"]))
        stats = cfg["execution"] in ("feedback","adaptive") and not cfg.get("no_feedback_stats")
        progress = bool(stats and cfg.get("share_links") and cfg.get("wire_routes") and not cfg.get("borrow"))
        for name,enabled in (("feedback_stats",stats),("progress_stats",progress)):
            if api.part_file(arm,name).is_file()!=enabled or (enabled and len(list(api.rows(arm,name)))!=1):
                raise ValueError(f"{label} inconsistent {name}")
        for name in ("nodes","tools"):
            if sum(1 for _ in table(name)) != int(counts[name]):
                raise ValueError(f"{label} truncated {name}")
        observed = [tuple(int(r[k]) for k in ("root","terminal","model_limit_ns","end_limit_ns"))
                    for r in api.rows(arm,"slo")]
        if observed != targets:
            raise ValueError(f"{label} changed or incomplete objective set")
        file = api.part_file(arm,"clock").with_suffix(".txt")
        n = api.prefix_parts(arm).get(file.name,0) if shared else 0
        raw = b"".join(api.prefix_blocks(arm,file.name,n)) + file.read_bytes()
        if not raw or raw.decode("utf-8").splitlines()[0] != clock_name(cfg):
            raise ValueError(f"{label} different batch clock")
        if cfg.get("memory") and not any(api.rows(arm,"allocation")):
            raise ValueError(f"{label} missing physical allocation")
        if bool(cfg.get("select_output")) != api.part_file(arm,"selection").is_file():
            raise ValueError(f"{label} output mode mismatch")


def initialize(api, root, binary, spec, directory, *, study_id=None, locked_group=False):
    if root.exists():
        raise FileExistsError(root)
    if (directory/"bundle.json").is_file():
        from research_api import check_bundle
        check_bundle(directory)
    with TemporaryDirectory(dir=root.parent) as tmp:
        stage = Path(tmp)/"study"
        stage.mkdir()
        runs, _, _ = api.freeze(spec,directory,stage)
        for label,cfg in runs.items():
            argv_for(api,label,cfg)
        (stage/"results").mkdir()
        code = driver(api)
        version = api.read_json(api.ROOT/"C22.json")
        if spec==api.read_json(api.ROOT/version["example_path"]):
            from policy_review import verify_launch
            verify_launch(api,version,runs)
        for name,key in version["artifacts"].items():
            if api.digest(api.ROOT/name)!=key:
                raise ValueError(f"installed build output changed: {name}")
        binary_sha = api.digest(binary)
        if version["artifacts"] and binary_sha!=version["artifacts"]["bin/"+api.BINARY.name]:
            raise ValueError("binary does not match the published C28 build")
        m = dict(schema=SCHEMA, study_id=study_id or uuid4().hex, release=code, driver_sha256=code["study.py"],
                 package_id=version["package_id"], parent=version["parent"], extensions=version["extensions"],
                 binary_sha256=binary_sha, platform=platform.platform(), python=sys.version.split()[0],
                 original_sha256=api.digest(stage/"original.json"), study_sha256=api.digest(stage/"study.json"),
                 inputs={p.name:api.digest(p) for p in (stage/"inputs").iterdir()},
                 jobs={}, reports={}, complete=False)
        if locked_group or "locked06" in spec.get("provenance",{}):
            m["locked_launch"] = "group" if locked_group else "independent"
        commit(api,stage,m)
        stage.rename(root)


def attempt_paths(root,label):
    return [root/"results"/label,root/(label+".stdout"),root/(label+".stderr")]


def failed_files(api,root,label):
    folder,out,err = attempt_paths(root,label)
    paths = [folder,out,err,*folder.rglob("*")]
    return {p.relative_to(root).as_posix():api.digest(p) if p.is_file() else None
            for p in paths if p.exists()}


def check_pending(api,root,label,job):
    if job is not None and (job["state"]!="failed" or job["exit"]==0 or
                            (job["exit"] is None and not job.get("before_launch"))):
        raise ValueError(f"invalid pending cell {label}")
    # A previous manifest may be internally consistent but older than the outputs.
    if ((root/"summary.csv").exists() or
            (job is None and any(p.exists() for p in attempt_paths(root,label))) or
            (job is not None and job.get("failed_files")!=failed_files(api,root,label))):
        raise ValueError(f"{label}: previous attempt conflicts with pending manifest")


def preserve_attempt(api, root, label, job):
    paths = attempt_paths(root,label)
    if job is not None or any(p.exists() for p in paths):
        prior = Path(mkdtemp(prefix="prior-"+label+"-",dir=root))
        api.dump(prior/"job.json",job)
        for p in paths:
            if p.exists():
                p.rename(prior/p.name)


def execute(api, dest, binary, *, spec=None, directory=None, limit=None, study_id=None):
    root, binary = Path(dest).resolve(), Path(binary).resolve()
    if limit is not None and (type(limit) is not int or limit<1):
        raise ValueError("limit must be a positive integer")
    if not binary.is_file():
        raise FileNotFoundError(f"missing {binary}. Build v21-history or set --binary")
    if spec is not None:
        initialize(api,root,binary,spec,directory,study_id=study_id)
    m = api.read_json(root/"manifest.json")
    if study_id is not None and m.get("study_id")!=study_id:
        raise ValueError("study directory does not belong to this delivery")
    check_manifest(api,root,m)
    if (api.digest(binary)!=m["binary_sha256"]
            or sys.version.split()[0]!=m["python"]):
        raise ValueError("resume needs the original program, C28 package, SDK and Python version")
    frozen = api.read_json(root/"study.json")
    if m.get("locked_launch")=="group" and "cut_group" not in m:
        raise ValueError("never resume an unfinished group as independent pairs")
    if "locked06" in frozen.get("provenance",{}):
        # No second call on an unknown exit or a process that already exited zero.
        for label,job in m["jobs"].items():
            if job["state"]=="started" or (job["state"]=="failed" and job["exit"]==0):
                raise ValueError(f"{label}: unresolved previous replay, retain this directory")
    runs = frozen["runs"]
    pending = []
    for label,cfg in runs.items():
        job = m["jobs"].get(label)
        if job and job["state"]=="done":
            if "cut_group" not in m:
                check_cell(api,root,m,label,cfg)
        else:
            # check_manifest already verified study_id and the exact argv.
            check_pending(api,root,label,job)
            pending.append(label)
    if m["complete"]:
        return
    for label in pending[:limit]:
        cfg = runs[label]
        preserve_attempt(api,root,label,m["jobs"].get(label))
        args = argv_for(api,label,cfg)
        job = dict(study_id=m["study_id"], argv=args, state="started", exit=None)
        m["jobs"][label] = job
        commit(api,root,m)
        before_launch = True
        rc = None
        try:
            with (root/(label+".stdout")).open("xb") as out, (root/(label+".stderr")).open("xb") as err:
                before_launch = False
                rc = subprocess.run([str(binary), *args], cwd=root, stdout=out, stderr=err).returncode
        except OSError as error:
            job.update(state="failed",exit=rc,before_launch=before_launch,failed_files=failed_files(api,root,label),
                       reason=str(error))
            commit(api,root,m)
            raise
        job.update(exit=rc, state="failed")
        if rc:
            job["failed_files"] = failed_files(api,root,label)
            commit(api,root,m)
            raise RuntimeError(f"{label} exit {rc}. See {root/(label+'.stderr')}")
        try:
            verify_return(api,root,label,cfg)
        except (ValueError, OSError, KeyError) as error:
            job["reason"] = str(error)
            commit(api,root,m)
            raise ValueError(f"{label} did not commit: {error}") from error
        job.update(state="done",outputs=outputs(api,root,label))
        commit(api,root,m)
    if limit is not None and len(pending)>limit:
        print(f"Paused after {limit} new runs. Resume {root}")
        return
    with TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp)
        api.report(root,stage,runs,frozen["budget"],m,frozen["rates"])
        m["reports"] = {p.name:api.digest(p) for p in stage.iterdir()}
        for name in m["reports"]:
            (stage/name).replace(root/name)
    m["report_driver_sha256"] = m["driver_sha256"]
    m["complete"] = True
    commit(api,root,m)
