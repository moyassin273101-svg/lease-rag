"""Vectors as pgvector text (``[0.1,0.2,...]``), passed as a bound ``text`` parameter and cast
in SQL (``$n::ext.vector``): no SQL is built from the values (CLAUDE.md rule 9)."""

import math
from collections.abc import Sequence


def vector_literal(vector: Sequence[float]) -> str:
    if not vector or not all(math.isfinite(value) for value in vector):
        msg = "a vector needs finite values"
        raise ValueError(msg)
    return "[" + ",".join(repr(float(value)) for value in vector) + "]"
