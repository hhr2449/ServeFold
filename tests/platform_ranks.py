"""Exact ranks at chunk, rational gap, single-token and tie boundaries."""
from contextlib import ExitStack
from fractions import Fraction
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"python"))
import ranks20 as ranks

ps = (50, 90, 95, 99, 100)
pairs = [(1, 3), (1, 3), (0, 1), (1, 524288), (1, 524287),
         (2**63 - 1, 1), (2**63 - 2, 524287), (2**63 - 1, 524288), (1, 2),
         (524287, 524288), (524286, 524287), (2, 6), (3, 9), (9, 11)]
for n, d in pairs:
    assert ranks.fraction(ranks.tpot_key(n, d)) == Fraction(n, d)
with tempfile.TemporaryDirectory() as tmp, ExitStack() as files:
    for chunk in [3, 14]:
        ranks.CHUNK = chunk
        for subset in ([], pairs[:1], pairs[:3], pairs[:4], pairs):
            current = ranks.Ranks(files, tmp, 13)
            for n, d in subset:
                current.append(ranks.tpot_key(n, d))
            actual = current.nearest(ps)
            reference = sorted(Fraction(n,d) for n,d in subset)
            for p in ps:
                v = ranks.fraction(actual[p]) if actual[p] is not None else None
                expected = reference[(len(reference)*p-1)//100] if reference else None
                assert v == expected, (chunk, p, v, expected)
print("exact rank checks passed")
