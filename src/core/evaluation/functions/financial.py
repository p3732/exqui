# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Financial functions: PMT."""

from ...base.values import NUM, FormulaError
from ...formula.function_names import FunctionName as F
from ._registry import builtin, num


@builtin(F.PMT, 3, 5)
def _pmt(ctx, rate, nper, pv, fv=None, kind=None):
    """Payment per period of a loan or annuity: rate per period, nper periods, present
    value pv, future value fv (0), payments at the end (kind 0) or beginning (else)."""
    rate, nper, pv = num(ctx, rate), num(ctx, nper), num(ctx, pv)
    fv = 0.0 if fv is None else num(ctx, fv)
    at_start = kind is not None and num(ctx, kind) != 0
    if nper == 0:
        raise FormulaError(NUM)
    try:
        growth = (1 + rate) ** nper
        if growth == 1:  # rate 0, or too small to matter
            return -(pv + fv) / nper
        result = -rate * (fv + pv * growth) / ((1 + rate * at_start) * (growth - 1))
    except OverflowError, ZeroDivisionError:
        raise FormulaError(NUM) from None
    if isinstance(result, complex):  # negative base with a fractional nper
        raise FormulaError(NUM)
    return result
