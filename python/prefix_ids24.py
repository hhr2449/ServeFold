"""G17's adjacent prefix encoder, with whole groups of fixed-size pages."""
from array import array
import sys


class PagePaths:
    native_i32 = sys.byteorder == "little" and array("i").itemsize == 4

    def __init__(self, width=1, *, packed=False):
        self.width = width
        self.nodes = {}
        self.labels = ()
        self.path = array("i") if packed else []
        self.packed = packed

    def encode(self, keys, loc):
        # Validate before equality: a bool or float can compare equal to an int.
        if not set(map(type, keys)) <= {str, int}:
            raise ValueError(f"{loc}.keys: expected string or integer labels")
        end = min(len(keys), len(self.labels))
        i = 0
        width = self.width
        while i + 256 <= end and keys[i:i+256] == self.labels[i:i+256]:
            i += 256
        path = self.path[:i*width]
        parent = path[-1] if i else -1
        nodes = self.nodes
        if width == 1:
            for label in keys[i:]:
                parent = nodes.setdefault((parent, label), len(nodes))
                path.append(parent)
        else:
            for label in keys[i:]:
                edge = (parent, label)
                group = nodes.get(edge)
                if group is None:
                    first = len(nodes) * width
                    seq = range(first, first+width)
                    group = nodes[edge] = array("i", seq) if self.packed else tuple(seq)
                path.extend(group)
                parent = group[-1]
        self.labels, self.path = keys, path
        return path
