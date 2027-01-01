"""Exact live24 exports after compile_plan validation. No execution state."""
import json
import struct


def trace24(out, templates, flow):
    # flow.cfg already has the KVT1 whole-prefix IDs, allocated parent first.
    # The greatest ID in each nonempty row is therefore its last entry.
    count = 1 + max((row[-1] for row in flow[1:] if row[2]), default=-1)
    with (out / "requests.kvt").open("xb") as dst:
        dst.write(struct.pack("<4siii", b"KVT1", 1, count, count))
        ones = struct.pack("<i", 1) * min(16384, count)
        for _ in range(count // 16384):
            dst.write(ones)
        dst.write(ones[:4 * (count % 16384)])
        dst.write(struct.pack("<i", len(templates)))
        for a, row in zip(templates, flow[1:], strict=True):
            n = row[2]
            dst.write(struct.pack("<q5i", a["at"], a["p"], a["d"], -1, 0, n))
            dst.write(struct.pack(f"<{n}i", *row[3:]))
    with (out / "flow.cfg").open("x", encoding="ascii") as dst:
        for row in flow:
            dst.write(" ".join(map(str, row)) + "\n")


def config24(path, config):
    """Same bytes as dumps(indent=2, ensure_ascii=False), at most one row live."""
    def indent(x, spaces):
        return json.dumps(x, indent=2, ensure_ascii=False).replace("\n", "\n" + spaces)

    def fields(obj, pad):
        for i, (name, value) in enumerate(obj.items()):
            if i:
                f.write(",")
            f.write("\n" + pad + json.dumps(name, ensure_ascii=False) + ": ")
            if pad == "  " and name == "requests":
                f.write("[")
                for j, req in enumerate(value):
                    if j:
                        f.write(",")
                    f.write("\n    {")
                    fields(req, "      ")
                    f.write("\n    }")
                f.write("\n  ]")
            elif name == "keys" and value:
                # Validated labels are strings or integers, never containers.
                row = json.dumps(value, ensure_ascii=False, separators=(",\n        ", ": "))
                f.write("[\n        " + row[1:-1] + "\n      ]")
            else:
                f.write(indent(value, pad))

    with path.open("x", encoding="utf8") as f:
        f.write("{")
        fields(config, "  ")
        f.write("\n}\n")
