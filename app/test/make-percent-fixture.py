"""Writes test/percent-fixture.json: how Python's `:.0%` shows every k/n and the engine's likely ends, n up to 2000.

Run from app/: uv run --project ../engine python test/make-percent-fixture.py
"""

import hashlib
import json
import math
from fractions import Fraction
from types import SimpleNamespace

from gg_eval.run import Result

MAX_N = 2000


def js_round(x: float) -> str:
    """What Math.round(x * 100) shows, for listing only the values where Python differs."""
    return f"{math.floor(Fraction(x * 100) + Fraction(1, 2))}%"


shares, likely, lines = [], [], []
for n in range(1, MAX_N + 1):
    for k in range(n + 1):
        share = k / n
        low, high = Result.likely.fget(SimpleNamespace(correct=k, graded=n))
        shown = [f"{share:.0%}", f"{low:.0%}", f"{high:.0%}"]
        lines.append(" ".join(shown))
        if shown[0] != js_round(share):
            shares.append([k, n, shown[0]])
        if shown[1] != js_round(low) or shown[2] != js_round(high):
            likely.append([k, n, low, high, shown[1], shown[2]])

digest = hashlib.sha256("\n".join(lines).encode()).hexdigest()
with open("test/percent-fixture.json", "w") as f:
    json.dump({"max_n": MAX_N, "sha256": digest, "shares": shares, "likely": likely}, f, separators=(",", ":"))
print(len(lines), len(shares), len(likely), digest)
