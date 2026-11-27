"""Which reader a file needs, by its extension."""

from typing import Literal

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
    """Read a workbook file without user interaction (e.g. a linked
    workbook); raises OSError/ValueError."""
    kind = kind_of(target)
    if kind == "xlsx":
        return xlsx_io.load(target)[0]
    if kind == "native":
        return native.load(target)
    raise ValueError(_("not a workbook Exqui can read"))
