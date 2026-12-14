# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""COUNTIF-style criteria ('>5', 'a*', 3) and Excel wildcards."""

import re
from collections.abc import Callable

from ..base.values import (
    CellError,
    Comparison,
    FormulaError,
    compare,
    is_number,
    number_from_text,
)

_CRIT_RE = re.compile(r"^(<=|>=|<>|<|>|=)?(.*)$", re.DOTALL)


def wildcard_regex(pattern: str) -> re.Pattern:
    out, i = [], 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "~" and i + 1 < len(pattern):
            out.append(re.escape(pattern[i + 1]))
            i += 2
            continue
        out.append(".*" if ch == "*" else "." if ch == "?" else re.escape(ch))
        i += 1
    return re.compile("".join(out), re.IGNORECASE | re.DOTALL)


def make_criterion(crit) -> Callable[[object], bool]:
    """Predicate for a criterion like '>5', 'a*', 3."""
    if isinstance(crit, CellError):
        raise FormulaError(crit)
    if crit is None:
        crit = ""
    if is_number(crit) or isinstance(crit, bool):
        return lambda v: (
            (is_number(v) or isinstance(v, bool))
            and v == crit
            and isinstance(v, bool) == isinstance(crit, bool)
        )
    m = _CRIT_RE.match(crit)
    op, operand = Comparison(m.group(1) or "="), m.group(2)
    target = number_from_text(operand)
    if target is not None:

        def pred(v):
            if not is_number(v):
                if op is Comparison.NE:
                    return True
                if op is Comparison.EQ and isinstance(v, str):
                    return number_from_text(v) == target
                return False
            return op.test_numbers(v, target)

        return pred
    if operand.upper() in ("TRUE", "FALSE"):
        b = operand.upper() == "TRUE"
        if op is Comparison.NE:
            return lambda v: v is not b
        return lambda v: isinstance(v, bool) and op.holds(compare(v, b))
    if op in (Comparison.EQ, Comparison.NE):
        if operand == "":
            empty = lambda v: v is None or v == ""
            return empty if op is Comparison.EQ else (lambda v: not empty(v))
        rx = wildcard_regex(operand)
        match = lambda v: isinstance(v, str) and rx.fullmatch(v) is not None
        return match if op is Comparison.EQ else (lambda v: not match(v))

    def text_pred(v):
        if not isinstance(v, str):
            return False
        return op.holds(compare(v, operand))

    return text_pred
