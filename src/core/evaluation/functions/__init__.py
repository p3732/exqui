# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Built-in spreadsheet functions.

Eager functions get evaluated args (scalars, or Grids for references/arrays);
lazy ones (IF, IFERROR, ...) get the AST nodes and evaluate them themselves.
"""

# importing registers the functions
from . import (  # noqa: F401
    arrays,
    conditional,
    date,
    financial,
    info,
    lambdas,
    logical,
    lookup,
    math,
    stats,
    strings,
)
from ._registry import (
    FUNCTIONS,
    Function,
    alias,
    boolean,
    fn,
    integer,
    iter_numbers,
    iter_values,
    num,
    text,
)

__all__ = [
    "alias",
    "boolean",
    "fn",
    "Function",
    "FUNCTIONS",
    "integer",
    "iter_numbers",
    "iter_values",
    "num",
    "text",
]


def _mark_lifted() -> None:
    """Single-value functions Excel 365 applies per element (=ABS(A1:A3) spills)."""
    from dataclasses import replace

    every = """ABS CEILING CEILING.MATH CHAR CLEAN CODE DATE DATEDIF DATEVALUE DAY DAYS
        EDATE EOMONTH EXACT EXP FIND FLOOR FLOOR.MATH HOUR INT ISBLANK ISERROR ISEVEN
        ISLOGICAL ISNA ISNUMBER ISODD ISTEXT LEFT LEN LN LOG10 LOWER MID MINUTE MOD
        MONTH MROUND N NOT PMT POWER PROPER QUOTIENT REPT RIGHT ROUND ROUNDDOWN ROUNDUP
        SEARCH SECOND SIGN SQRT SUBSTITUTE T TEXT TEXTAFTER TEXTBEFORE TIME TIMEVALUE
        TRIM TRUNC UPPER VALUE WEEKDAY YEAR""".split()
    positions = {
        "VLOOKUP": (0,),
        "HLOOKUP": (0,),
        "MATCH": (0,),
        "XLOOKUP": (0,),
        "COUNTIF": (1,),
        "SUMIF": (1,),
        "AVERAGEIF": (1,),
    }
    for name in every:
        positions[name] = "all"
    for name, lift in positions.items():
        spec = FUNCTIONS[name]
        if not spec.lazy:  # lazy functions handle arrays themselves
            FUNCTIONS[name] = replace(spec, lift=lift)


_mark_lifted()
