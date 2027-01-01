"""Import host-clock boundaries into the prepared component price table."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
from device24 import STACK, FIELDS, fit, mismatch


def import_capture(doc):
    if doc["schema"] != "ServeFold.capture24/1" or doc["unit"] != "ns":
        raise ValueError("expected capture24/1 in integer ns")
    target = doc["target"]
    bad = sorted(set(mismatch(STACK,target)) | (target.keys()-STACK.keys()))
    if bad:
        raise ValueError("capture target mismatch " + ", ".join(bad))
    samples, waits = [], []
    for row in doc["traces"]:
        ident = {k:row[k] for k in ("archive","id","role")}
        label = row["archive"] + "/" + row["id"]
        role = row["role"]
        if role not in FIELDS:
            raise ValueError(label + " unknown role")
        def count(field):
            value = row.get(field)
            if type(value) is not int or value < 0:
                raise ValueError(label + " expected nonnegative integer " + field)
            return value
        def durations(*keys):
            marks = [count(k) for k in keys]
            if marks != sorted(marks):
                raise ValueError(label + " out-of-order clock " + ", ".join(keys))
            return [b-a for a,b in zip(marks, marks[1:])]
        n = count("prompt")
        if role != "local":
            n -= target["suffix"]
            if count("packet_bytes") != n//target["page"]*target["page_bytes"] + target["header"]:
                raise ValueError(label + " packet layout mismatch")
        if role == "P":
            values = durations("start","first","returned") + [count("pack_ns")]
        else:
            if count("outputs") != target["outputs"]:
                raise ValueError(label + " output count mismatch")
            if role == "remote":
                if count("loaded") != n:
                    raise ValueError(label + " wrong number of loaded positions")
                wire, wait = durations("sent","received","start")
                waits.append(ident | dict(wait_ns=wait))
                values = [wire] + durations("start","verified","published","registered","first","finish","released")
            else:
                values = durations("start","first","finish","released")
        samples.append(ident | dict(tokens=n,ns=dict(zip(FIELDS[role],values,strict=True))))
    dataset = dict(schema="ServeFold.pdsamples24/1",unit="ns",target=target,sources=doc["sources"],samples=samples)
    return dataset,fit(dataset),waits


def export(source, folder):
    raw = Path(source).read_bytes()
    samples,profile,waits = import_capture(json.loads(raw))
    report = dict(schema="ServeFold.import24/1",scope="prepared",measured_online=False,
                  capture_sha256=hashlib.sha256(raw).hexdigest(),profile_content=profile["content"],
                  input_digest=profile["input_digest"],samples=len(samples["samples"]),
                  excluded_receive_to_dispatch_ns=sum(x["wait_ns"] for x in waits),
                  packet_waits=waits)
    out = Path(folder)
    out.mkdir()
    for key,value in (("target",samples["target"]), ("samples",samples), ("profile",profile), ("import",report)):
        # The shipped calibration files use CRLF. The receipt binds file
        # bytes as well as the canonical digest of the price components.
        with (out/(key+".json")).open("x",encoding="utf8",newline="\r\n") as f:
            json.dump(value,f,indent=2)
    return {k:v for k,v in report.items() if k!="packet_waits"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("new_directory")
    a = parser.parse_args()
    try:
        print(json.dumps(export(a.source,a.new_directory)))
    except (KeyError,ValueError,FileExistsError) as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()
