# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Which reader a file needs, by its extension."""

from typing import Literal

from ..evaluation.engine import CalcEngine
from ..model.workbook import Workbook
from . import gfile, native, xlsx_io

CSV_EXTENSIONS = (".csv", ".tsv", ".txt")

Kind = Literal["xlsx", "csv", "native"]


def kind_of(target: gfile.Target) -> Kind | None:
    """File kind by extension: "xlsx", "csv", "native" (.exqui) or None."""
    lower = gfile.basename(target).lower()
    if lower.endswith(xlsx_io.XLSX_EXTENSIONS):
        return "xlsx"
    if lower.endswith(CSV_EXTENSIONS):
        return "csv"
    if lower.endswith(native.EXTENSION):
        return "native"
    return None


def read_workbook(target: gfile.Target) -> Workbook:
    """Non-interactive read with calculated values; raises OSError, ValueError, XlsxError."""
    kind = kind_of(target)
    if kind == "xlsx":
        wb = xlsx_io.load(target)[0]
    elif kind == "native":
        wb = native.load(target)
    else:
        raise ValueError(_("not a workbook Exqui can read"))
    calc = CalcEngine(wb)
    calc.recalculate(calc.rebuild())
    return wb
