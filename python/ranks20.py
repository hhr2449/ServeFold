"""Exact nearest ranks from sorted, fixed-width runs with a bounded Python heap."""
from fractions import Fraction
from heapq import merge
from tempfile import TemporaryFile

CHUNK = 131072
MAX_DEN = 1 << 19
SHIFT = 40


def tpot_key(delta, den):
    # Distinct fractions with denominators <= 2^19 differ by >= 2^-38.
    # Rounding down by < 2^-40 preserves order and the unique nearest rational.
    if not 1 <= den <= MAX_DEN:
        raise ValueError("TPOT denominator exceeds the KVT length domain")
    return (delta << SHIFT) // den


def fraction(key):
    return Fraction(key, 1 << SHIFT).limit_denominator(MAX_DEN)


class Ranks:
    """Spill sorted runs into one file per metric. No file is opened for small inputs."""

    def __init__(self, files, directory, width=8):
        self.files = files
        self.directory = directory
        self.width = width
        self.buffer = []
        self.runs = []
        self.spool = None
        self.count = 0

    def append(self, value):
        if len(self.buffer) == CHUNK:
            self.spill()
        self.buffer.append(value)
        self.count += 1

    def spill(self):
        if self.spool is None:
            self.spool = self.files.enter_context(TemporaryFile(dir=self.directory))
        self.buffer.sort()
        self.runs.append((self.spool.tell(), len(self.buffer)))
        for pos in range(0, len(self.buffer), 8192):
            self.spool.write(b"".join(x.to_bytes(self.width, "big") for x in self.buffer[pos:pos+8192]))
        self.buffer.clear()

    def stream(self, offset, count):
        size = self.width
        while count:
            take = min(count, 4096)
            self.spool.seek(offset)
            block = self.spool.read(size*take)
            if len(block) != size*take:
                raise OSError("truncated external rank run")
            for pos in range(0, len(block), size):
                yield block[pos:pos+size]
            count -= take
            offset += len(block)

    def nearest(self, percentiles):
        if not self.count:
            return {p: None for p in percentiles}
        ranks = {p: (p*self.count-1)//100 for p in percentiles}
        if not self.runs:
            self.buffer.sort()
            return {p: self.buffer[i] for p, i in ranks.items()}
        self.spill()
        self.spool.flush()
        values = dict.fromkeys(ranks.values())
        final = max(values)
        for i, key in enumerate(merge(*(self.stream(*run) for run in self.runs))):
            if i in values:
                values[i] = int.from_bytes(key, "big")
                if i == final:
                    break
        return {p: values[i] for p, i in ranks.items()}
