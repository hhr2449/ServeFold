"""Classify native timing fields after the business and file checks have succeeded."""
from hashlib import sha256

REPLAY = b"arm,method,id,attempt,dispatch_id,at_ns,files,bytes,build_prefix_wall_ns,checkpoint_wall_ns"
COPY = b"state_wall_ns,prefix_files_wall_ns"


def components(root, manifest, method, order):
    # Every projection is a pair, even when the native file contains three arms.
    group = manifest.get("cut_group")
    errors = []
    calls = []

    def counters(label, name, header, count):
        key = f"results/{label}/{name}.csv"
        outputs = manifest["jobs"][label]["outputs"]
        if key not in outputs:
            errors.append(f"{key}: missing at commit")
            return []
        data = (root/key).read_bytes()
        if sha256(data).hexdigest() != outputs[key]:
            raise ValueError(f"{key}: changed since commit")
        lines = data.splitlines()
        if not data.endswith(b"\n") or len(lines)!=count+1 or lines[0]!=header:
            errors.append(f"{key}: incomplete record or wrong schema")
            return []
        columns = header.split(b",")
        values = []
        for i,line in enumerate(lines[1:],1):
            row = line.split(b",")
            if len(row)!=len(columns) or any(not x.isdigit() or len(x)>19 or int(x)>2**63-1
                                             for x in row[-2:]):
                errors.append(f"{key}: invalid duration fields at row {i}")
                return []
            values.append({k.decode("ascii"):int(x) for k,x in zip(columns[-2:],row[-2:])})
        return values

    for i,label in enumerate(order):
        if not group or i==0:
            calls.append(dict(arms=[],copies=[]))
        call = calls[-1]
        pair = counters(label,"replay",REPLAY,2)
        if pair:
            # The grouped receipt already binds both projected bases byte-for-byte.
            if not group or i==0:
                call["arms"].append(dict(arm="base" if group else label+".base",**pair[0]))
            call["arms"].append(dict(arm=label+".changed",**pair[1]))
        if method=="fork":
            copy = counters(label,"copy",COPY,1)
            if copy:
                operation = "clone" if group and label!=group["primary"] else "save"
                call["copies"].append(dict(target=label,operation=operation,**copy[0]))
        elif f"results/{label}/copy.csv" in manifest["jobs"][label]["outputs"]:
            errors.append(f"{label}: unexpected replay copy receipt")

    origin = dict(study_id=manifest["study_id"],snapshot_sha256=manifest["snapshot_sha256"],
                  scope="committed_native_components_only")
    if errors:
        return dict(origin,status="refused",issues=errors,calls=None)
    return dict(origin,status="complete",calls=calls)


def compare_components(fork, control, aligned):
    issues = []
    if not aligned:
        issues.append("different_native_schedule")
    for name,receipt in (("fork",fork),("control",control)):
        if receipt["status"]!="complete":
            issues.append(name+"_components_unavailable")
    return dict(status="refused" if issues else "comparable",issues=issues,
                fork=fork,control=control,scope="committed_native_components_only")
