"""Pivot tables (GTK-free): summaries of a source range by row and column
fields.

The definition (PivotTable) lives in Sheet.pivots of the sheet showing it;
its output is written as plain cells at `anchor` by `refresh()` without undo
steps, like recalculated results, so formulas, files and exports see
ordinary values. The source is a formula reference (sheet-qualified Area), so
it follows renames, row/column changes and moves like chart series
(Workbook._rewrite_formulas through core.positioned).
"""

from dataclasses import dataclass, replace

from ..formula import ParseError, parse_formula, to_formula
from ..formula.nodes import Area
from ..model.address import Axis, Range, cell_name, parse_cell
from ..model.sheet import DEFAULT_STYLE, Content, Sheet
from ..model.values import CellError, is_number
from ..presentation.userinput import value_raw

FUNCTIONS = ("sum", "count", "average", "min", "max")
_LABELS = {"sum": "Sum", "count": "Count", "average": "Average", "min": "Min", "max": "Max"}
GRAND_TOTAL = "Grand Total"  # untranslated label in cells, like Excel's default
BLANK = "(blank)"


@dataclass(frozen=True, slots=True)
class PivotTable:
    name: str
    source: object  # absolute Area tree with sheet (header row first)
    anchor: tuple[int, int]  # top-left output cell on the pivot's sheet
    rows: tuple[str, ...] = ()  # field names (source header labels)
    cols: tuple[str, ...] = ()
    values: tuple[tuple[str, str], ...] = ()  # (field, function in FUNCTIONS)
    # (field, shown items as texts); rows whose field value is not shown are left out
    filters: tuple[tuple[str, tuple[str, ...]], ...] = ()
    row_totals: bool = True  # grand total row at the bottom
    col_totals: bool = True  # grand total columns (with column fields)
    # output area of the last refresh (saved, so a reloaded file can be cleared)
    area: Range | None = None

    @property
    def source_text(self) -> str:
        return to_formula(self.source)[1:]

    def to_dict(self) -> dict:
        out: dict = {
            "name": self.name,
            "source": self.source_text,
            "anchor": cell_name(*self.anchor),
            "rows": list(self.rows),
            "cols": list(self.cols),
            "values": [list(v) for v in self.values],
        }
        if self.filters:
            out["filters"] = [[f, list(items)] for f, items in self.filters]
        if not self.row_totals:
            out["row_totals"] = False
        if not self.col_totals:
            out["col_totals"] = False
        if self.area is not None:
            out["area"] = self.area.to_a1()
        return out

    @classmethod
    def from_dict(cls, data: dict) -> PivotTable:
        return cls(
            str(data["name"]),
            parse_formula("=" + str(data["source"])),
            parse_cell(str(data["anchor"])),
            tuple(str(f) for f in data.get("rows", [])),
            tuple(str(f) for f in data.get("cols", [])),
            tuple((str(f), str(fn)) for f, fn in data.get("values", [])),
            tuple((str(f), tuple(str(i) for i in items)) for f, items in data.get("filters", [])),
            bool(data.get("row_totals", True)),
            bool(data.get("col_totals", True)),
            Range.parse(data["area"]) if data.get("area") else None,
        )


def is_valid(pivot: PivotTable) -> bool:
    return (
        bool(pivot.name)
        and isinstance(pivot.source, Area)
        and pivot.source.sheet is not None
        and all(fn in FUNCTIONS for _f, fn in pivot.values)
    )


def make_source(sheet_name: str, rng: Range) -> Area:
    return Area(sheet_name, rng.top, rng.left, rng.bottom, rng.right, True, True, True, True)


def parse_source(text: str, default_sheet: str) -> Area:
    """Typed source range ("A1:D20", "Data!A1:D20"); raises ValueError."""
    text = text.strip().removeprefix("=")
    try:
        tree = parse_formula("=" + text)
    except ParseError as e:
        raise ValueError(str(e)) from e
    if not isinstance(tree, Area) or tree.book is not None or tree.sheet_end is not None:
        raise ValueError("expected a range")
    rng = tree.range
    if rng.rows < 2:
        raise ValueError("a header row and data are needed")
    return make_source(tree.sheet or default_sheet, rng)


def value_label(field: str, function: str) -> str:
    """Header of a value column, as in Excel ("Sum of Sales")."""
    return f"{_LABELS[function]} of {field}"


# ------------------------------------------------------------ the data


@dataclass(slots=True)
class Source:
    fields: list[str]  # header labels, in column order
    records: list[list]  # values per data row
    formats: list[str]  # number format of each column's first data cell


def read_source(wb, pivot: PivotTable) -> Source | None:
    """The source's header and data rows; None if its sheet is gone or the
    reference became #REF!."""
    area = pivot.source
    if not isinstance(area, Area):
        return None
    sheet = wb.sheet_by_name(area.sheet) if area.sheet else None
    if sheet is None or sheet.chart is not None:
        return None
    rng = area.range
    used_rows, used_cols = sheet.extent()  # whole columns/rows: only the used part
    rng = Range(
        rng.top,
        rng.left,
        min(rng.bottom, max(rng.top, used_rows - 1)),
        min(rng.right, max(rng.left, used_cols - 1)),
    )
    fields = []
    for c in range(rng.left, rng.right + 1):
        label = _text(sheet.value(rng.top, c))
        fields.append(label or f"Column{c - rng.left + 1}")
    records = [
        [sheet.value(r, c) for c in range(rng.left, rng.right + 1)]
        for r in range(rng.top + 1, rng.bottom + 1)
    ]
    # trailing empty rows of a generous source range are no data
    while records and all(v is None for v in records[-1]):
        records.pop()
    formats = [sheet.style(rng.top + 1, c).number_format for c in range(rng.left, rng.right + 1)]
    return Source(fields, records, formats)


def items(source: Source, field: str) -> list[str]:
    """The distinct values of a field as texts, sorted (for filters)."""
    i = source.fields.index(field)
    return [item_text(k) for k in sorted({_key(r[i]) for r in source.records}, key=_order)]


def item_text(value) -> str:
    """A field value as filters list and compare it ("(blank)" for none)."""
    return _text(_key(value)) or BLANK


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if is_number(value):
        return value_raw(value)
    if isinstance(value, CellError):
        return value.code
    return str(value)


def _key(value):
    """Grouping key: numbers and booleans by value, texts case-insensitively."""
    if isinstance(value, str):
        return value.strip()
    return value


def _order(key):
    """Numbers, then texts, then booleans, errors and blanks."""
    if key is None:
        return (4, 0, "")
    if isinstance(key, bool):
        return (2, int(key), "")
    if is_number(key):
        return (0, key, "")
    if isinstance(key, CellError):
        return (3, 0, key.code)
    return (1, 0, str(key).casefold())


def _aggregate(function: str, values: list):
    numbers = [v for v in values if is_number(v) and not isinstance(v, bool)]
    if function == "count":
        return sum(1 for v in values if v is not None and v != "")
    if function == "sum":
        return sum(numbers) if numbers else 0
    if not numbers:
        return None
    if function == "average":
        return sum(numbers) / len(numbers)
    return min(numbers) if function == "min" else max(numbers)


# ---------------------------------------------------------- the output


def compute(wb, pivot: PivotTable) -> dict[tuple[int, int], Content] | None:
    """Output cells relative to the anchor {(dr, dc): Content}; None if the
    source cannot be read or a field is missing."""
    source = read_source(wb, pivot)
    if source is None:
        return None
    names = [
        *pivot.rows,
        *pivot.cols,
        *(f for f, _fn in pivot.values),
        *(f for f, _ in pivot.filters),
    ]
    if any(n not in source.fields for n in names):
        return None
    index = {f: i for i, f in enumerate(source.fields)}
    records = source.records
    for field, shown in pivot.filters:
        allowed = set(shown)
        i = index[field]
        records = [r for r in records if item_text(r[i]) in allowed]

    def key_of(record, fields):
        return tuple(_key(record[index[f]]) for f in fields)

    row_keys = sorted(
        {key_of(r, pivot.rows) for r in records}, key=lambda k: [_order(x) for x in k]
    )
    col_keys = sorted(
        {key_of(r, pivot.cols) for r in records}, key=lambda k: [_order(x) for x in k]
    )
    if not pivot.cols:
        col_keys = [()]
    groups: dict[tuple, list] = {}
    for r in records:
        groups.setdefault((key_of(r, pivot.rows), key_of(r, pivot.cols)), []).append(r)
    values = pivot.values or ()

    def cell(records_in, field, function):
        i = index[field]
        return _aggregate(function, [r[i] for r in records_in])

    bold = DEFAULT_STYLE.with_(bold=True)
    formats = {f: source.formats[index[f]] for f, _fn in values}
    out: dict[tuple[int, int], Content] = {}

    def put(dr, dc, value, style=DEFAULT_STYLE):
        out[(dr, dc)] = Content(value_raw(value), style)

    # header: row field names, then one column per (column key, value field)
    for j, field in enumerate(pivot.rows):
        put(0, j, field, bold)
    first = max(1, len(pivot.rows))
    columns: list[tuple[tuple | None, str, str]] = []  # (col key or None = total, field, fn)
    for ck in col_keys:
        for field, fn in values:
            columns.append((ck, field, fn))
    if pivot.cols and pivot.col_totals:
        for field, fn in values:
            columns.append((None, field, fn))
    for j, (ck, field, fn) in enumerate(columns):
        parts = [] if ck is None else [_text(x) or BLANK for x in ck]
        if ck is None:
            parts = [GRAND_TOTAL]
        if len(values) > 1 or not parts:
            parts.append(value_label(field, fn))
        put(0, first + j, " / ".join(parts), bold)
    if not columns and not pivot.rows:
        return {(0, 0): Content(value_raw(pivot.name), bold)}

    def style_for(field, fn):
        fmt = formats.get(field) if fn != "count" else None
        return DEFAULT_STYLE.with_(number_format=fmt) if fmt else DEFAULT_STYLE

    dr = 1
    for rk in row_keys if pivot.rows else [()]:
        for j, x in enumerate(rk):
            put(dr, j, _text(x) or BLANK)
        for j, (ck, field, fn) in enumerate(columns):
            if ck is None:
                rows_in = [r for (a, _b), rs in groups.items() if a == rk for r in rs]
            else:
                rows_in = groups.get((rk, ck), [])
            put(dr, first + j, cell(rows_in, field, fn), style_for(field, fn))
        dr += 1
    if pivot.rows and pivot.row_totals:
        put(dr, 0, GRAND_TOTAL, bold)
        for j, (ck, field, fn) in enumerate(columns):
            rows_in = (
                records
                if ck is None
                else [r for (_a, b), rs in groups.items() if b == ck for r in rs]
            )
            put(
                dr,
                first + j,
                cell(rows_in, field, fn),
                bold.with_(number_format=style_for(field, fn).number_format),
            )
    return out


def output_range(anchor: tuple[int, int], cells: dict) -> Range | None:
    if not cells:
        return None
    rows = [r for r, _c in cells]
    cols = [c for _r, c in cells]
    return Range(anchor[0], anchor[1], anchor[0] + max(rows), anchor[1] + max(cols))


def refresh_changes(sheet: Sheet, pivot: PivotTable, cells: dict):
    """(cell changes, new area) to show computed cells at the anchor:
    clears what the last output covered beyond the new one. None if the new
    area would cover other content (Excel asks; Exqui keeps the old output)."""
    r0, c0 = pivot.anchor
    new_area = output_range(pivot.anchor, cells)
    changes: dict = {}
    if new_area is not None:
        own = pivot.area
        for r, c in new_area.cells():
            cell = sheet.cells.get((r, c))
            if cell is not None and cell.raw and (own is None or not own.contains(r, c)):
                return None
        for (dr, dc), content in cells.items():
            changes[(r0 + dr, c0 + dc)] = content
    if pivot.area is not None:
        for pos in pivot.area.cells():
            if pos not in changes and (new_area is None or not new_area.contains(*pos)):
                changes[pos] = None
    return changes, new_area


# ----------------------------------------------- positions and references


def at(sheet: Sheet, row: int, col: int) -> PivotTable | None:
    """The pivot whose output covers the cell."""
    for pivot in sheet.pivots:
        if pivot.area is not None and pivot.area.contains(row, col):
            return pivot
    return None


BLOCKED_OPERATIONS = frozenset(
    {"edit", "insert_cells", "merge", "sort", "link", "delete_rows", "delete_columns"}
)


def blocked(sheet: Sheet, operation: str, rng: Range | None) -> str | None:
    """Message when operation would change a pivot's output cells."""
    if rng is None or operation not in BLOCKED_OPERATIONS:
        return None
    for pivot in sheet.pivots:
        if pivot.area is not None and pivot.area.intersect(rng) is not None:
            return _("Cannot change part of a pivot table")
    return None


def _shift_point(pivot: PivotTable, axis: Axis, new) -> PivotTable | None:
    x = new(axis.pick(*pivot.anchor))
    if x is None:
        return None
    anchor = axis.place(*pivot.anchor, x)
    area = pivot.area
    if area is not None:
        start, end = axis.span(area)
        a, b = new(start), new(end)
        area = None if a is None or b is None else axis.with_span(area, a, b)
    return replace(pivot, anchor=anchor, area=area)


def insert_lines(pivots: list, axis: Axis, index: int, count: int) -> list:
    def new(x):
        x = x + count if x >= index else x
        return x if x < axis.limit else None

    return [p for p in (_shift_point(p, axis, new) for p in pivots) if p is not None]


def delete_lines(pivots: list, axis: Axis, index: int, count: int) -> list:
    """Pivots whose anchor is deleted are removed (their output with it)."""

    def new(x):
        if index <= x < index + count:
            return None
        return x - count if x >= index + count else x

    return [p for p in (_shift_point(p, axis, new) for p in pivots) if p is not None]


def rewrite_sources(pivots: list, fn) -> list:
    """Pivots with fn(tree) applied to their source references."""
    return [replace(p, source=fn(p.source)) for p in pivots]


def unique_name(wb) -> str:
    taken = {p.name.casefold() for s in wb.sheets for p in s.pivots}
    i = 1
    while f"pivottable{i}" in taken:
        i += 1
    return f"PivotTable{i}"


def uses_cells(pivot: PivotTable, cells) -> bool:
    """Whether any (sheet, row, col) of `cells` lies in the pivot's source."""
    area = pivot.source
    if not isinstance(area, Area):
        return False
    rng = area.range
    return any(
        s.name.casefold() == (area.sheet or "").casefold() and rng.contains(r, c)
        for s, r, c in cells
    )
