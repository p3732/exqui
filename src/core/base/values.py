# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Cell value types, error values and Excel-like coercion rules.

A cell value is one of: None (empty), float, str, bool, CellError.
"""

import locale
import math
import re
from enum import StrEnum


class CellError:
    """Error value such as #DIV/0!, interned per code."""

    __slots__ = ("code",)
    _instances: dict[str, CellError] = {}

    def __new__(cls, code: str) -> CellError:
        inst = cls._instances.get(code)
        if inst is None:
            inst = super().__new__(cls)
            inst.code = code
            cls._instances[code] = inst
        return inst

    def __repr__(self) -> str:
        return f"CellError({self.code!r})"

    def __str__(self) -> str:
        return self.code

    def __reduce__(self):
        return (CellError, (self.code,))


DIV0 = CellError("#DIV/0!")
NA = CellError("#N/A")
NAME = CellError("#NAME?")
NULL = CellError("#NULL!")
NUM = CellError("#NUM!")
REF = CellError("#REF!")
VALUE = CellError("#VALUE!")
CIRC = CellError("#CIRC!")
PARSE = CellError("#ERROR!")  # formula could not be parsed
SPILL = CellError("#SPILL!")  # the cells an array result needs are not free
CALC = CellError("#CALC!")  # e.g. an empty array (FILTER without matches)

ERROR_CODES = {e.code: e for e in (DIV0, NA, NAME, NULL, NUM, REF, VALUE, CIRC, PARSE, SPILL, CALC)}


class FormulaError(Exception):
    """Raised during evaluation; carries the resulting error value."""

    def __init__(self, error: CellError):
        super().__init__(error.code)
        self.error = error


def is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def check_number(x: float) -> float:
    if isinstance(x, complex) or math.isnan(x) or math.isinf(x):
        raise FormulaError(NUM)
    return float(x)


def format_general(x: float) -> str:
    """Number as the 'General' format shows it."""
    if math.isnan(x) or math.isinf(x):
        return NUM.code
    if x == int(x) and abs(x) < 1e15:
        return str(int(x))
    s = f"{x:.15g}"
    return s.replace("e+", "E+").replace("e-", "E-")


_DECIMAL = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


def number_from_text(s: str) -> float | None:
    """Finite number in plain decimal notation ("1e3", " -2.5 "), else None;
    unlike float(), rejects "inf", "nan", "1_000"."""
    s = s.strip()
    if not _DECIMAL.fullmatch(s):
        return None
    x = float(s)
    return x if math.isfinite(x) else None


def to_number(v) -> float:
    if v is None:
        return 0.0
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if is_number(v):
        return float(v)
    if isinstance(v, str):
        x = number_from_text(v)
        if x is None:
            raise FormulaError(VALUE)
        return x
    if isinstance(v, CellError):
        raise FormulaError(v)
    raise FormulaError(VALUE)


def to_text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if is_number(v):
        return format_general(v)
    if isinstance(v, str):
        return v
    if isinstance(v, CellError):
        raise FormulaError(v)
    raise FormulaError(VALUE)


def to_bool(v) -> bool:
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if is_number(v):
        return v != 0
    if isinstance(v, str):
        up = v.strip().upper()
        if up == "TRUE":
            return True
        if up == "FALSE":
            return False
        raise FormulaError(VALUE)
    if isinstance(v, CellError):
        raise FormulaError(v)
    raise FormulaError(VALUE)


def type_rank(v) -> int:
    """Excel's order of value kinds: numbers (0) < text (1) < booleans (2)."""
    if isinstance(v, bool):
        return 2
    if isinstance(v, str):
        return 1
    return 0


class Comparison(StrEnum):
    EQ = "="
    NE = "<>"
    LT = "<"
    GT = ">"
    LE = "<="
    GE = ">="

    def holds(self, compare_result: int) -> bool:
        match self:
            case Comparison.EQ:
                return compare_result == 0
            case Comparison.NE:
                return compare_result != 0
            case Comparison.LT:
                return compare_result < 0
            case Comparison.GT:
                return compare_result > 0
            case Comparison.LE:
                return compare_result <= 0
            case Comparison.GE:
                return compare_result >= 0

    def test_numbers(self, a: float, b: float) -> bool:
        return self.holds((a > b) - (a < b))


class BoundaryOperator(StrEnum):
    BETWEEN = "between"
    NOT_BETWEEN = "notBetween"
    EQ = Comparison.EQ.value
    NE = Comparison.NE.value
    GT = Comparison.GT.value
    LT = Comparison.LT.value
    GE = Comparison.GE.value
    LE = Comparison.LE.value

    @property
    def two_bounds(self) -> bool:
        return self in (BoundaryOperator.BETWEEN, BoundaryOperator.NOT_BETWEEN)

    def matches(self, x: float, bounds: list[float]) -> bool:
        if self.two_bounds:
            inside = min(bounds) <= x <= max(bounds)
            return inside if self is BoundaryOperator.BETWEEN else not inside
        return Comparison(self.value).test_numbers(x, bounds[0])


def compare(a, b) -> int:
    """Excel ordering (-1, 0, 1): numbers < text < booleans, text
    case-insensitive; None acts as the other type's zero value."""
    for v in (a, b):
        if isinstance(v, CellError):
            raise FormulaError(v)
    if a is None and b is None:
        return 0
    if a is None:
        a = "" if isinstance(b, str) else (False if isinstance(b, bool) else 0.0)
    if b is None:
        b = "" if isinstance(a, str) else (False if isinstance(a, bool) else 0.0)
    ra, rb = type_rank(a), type_rank(b)
    if ra != rb:
        return -1 if ra < rb else 1
    if ra == 1:
        a, b = a.casefold(), b.casefold()
    return (a > b) - (a < b)


# ------------------------------------------------------- sort order
# numbers, text in locale collation, booleans, errors; blanks last in both directions


def _sort_rank(value) -> int:
    """type_rank, then errors (3) and blanks (4)."""
    if value is None or value == "":
        return 4
    if isinstance(value, CellError):
        return 3
    return type_rank(value)


def collation_key(text: str) -> str:
    """Case-insensitive key for alphabetical order in the locale's collation."""
    return locale.strxfrm(text.casefold().replace("\0", ""))


def sort_key(value, case_sensitive: bool = False):
    """Key for ascending order (blanks last)."""
    rank = _sort_rank(value)
    if rank == 0 or rank == 2:
        return (rank, float(value), "")
    if rank == 1:
        text = str(value)
        if case_sensitive:  # alphabetical, lowercase before uppercase on ties
            return (rank, 0.0, collation_key(text), text.swapcase())
        return (rank, 0.0, collation_key(text))
    if rank == 3:
        return (rank, 0.0, value.code)
    return (rank, 0.0, "")


def compare_sort_keys(a, b, descending: bool) -> int:
    if a[0] == 4 or b[0] == 4:  # blanks last in both directions
        return (a[0] == 4) - (b[0] == 4)
    result = (a > b) - (a < b)
    return -result if descending else result
