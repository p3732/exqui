"""Excel tables (GTK-free).

A named range on one sheet: header row (column names = header cell texts),
data rows, optional totals row. Structured references (formula.nodes.StructRef):
Table1[Price], [@Price] (this row), Table1[[#Headers],[A]:[B]], Table1[#Totals],
bare table name (data). Resolved at evaluation, so a removed table/column
gives #REF! (and works again after undo); renames rewrite formulas.

Calculated columns: a formula typed into an empty column fills all data
rows, including rows added later.
"""

from dataclasses import dataclass, replace

from ..formula import ParseError, parse_formula, to_formula
from ..formula.nodes import Area, ErrorLit, Name, Ref, StructRef, transform
from ..formula.refshift import shift_for_copy
from ..model.address import Axis, Range, delete_span, insert_span
from ..model.values import REF, VALUE, FormulaError
from ..positioning.positions import move_list
from . import filters
from .names import is_valid_name

DEFAULT_STYLE = "TableStyleMedium2"
# totals row functions (Excel's totalsRowFunction) -> SUBTOTAL function numbers
TOTAL_FUNCTIONS = {
    "average": 101,
    "count": 103,
    "countNums": 102,
    "max": 104,
    "min": 105,
    "stdDev": 107,
    "sum": 109,
    "var": 110,
}


@dataclass(frozen=True, slots=True)
class Column:
    name: str
    total_function: str = ""  # TOTAL_FUNCTIONS key, or "" (label/none/custom)
    total_label: str = ""
    formula: str = ""  # calculated column: canonical formula (no '=') of the first data row


@dataclass(frozen=True, slots=True)
class Table:
    name: str
    range: Range
    columns: tuple[Column, ...]
    header: bool = True
    totals: bool = False
    banded: bool = True
    style: str = DEFAULT_STYLE
    filter_buttons: bool = True  # filter buttons in the header row (core.filters)
    criteria: tuple = ()  # core.filters.Criterion of filtered columns
    sort: tuple[int, bool] | None = None  # (column, descending) of the last sort

    # ---------------------------------------------------------- geometry

    @property
    def header_row(self) -> int | None:
        return self.range.top if self.header else None

    @property
    def totals_row(self) -> int | None:
        return self.range.bottom if self.totals else None

    @property
    def data(self) -> Range:
        top = self.range.top + (1 if self.header else 0)
        bottom = self.range.bottom - (1 if self.totals else 0)
        return Range(top, self.range.left, bottom, self.range.right)

    def column_index(self, name: str) -> int | None:
        folded = name.casefold()
        for i, column in enumerate(self.columns):
            if column.name.casefold() == folded:
                return i
        return None

    def contains(self, row: int, col: int) -> bool:
        return self.range.contains(row, col)

    # --------------------------------------------------- (de)serialising

    def to_dict(self) -> dict:
        out: dict = {"name": self.name, "range": self.range.to_a1()}
        out["columns"] = [
            {
                k: v
                for k, v in (
                    ("name", c.name),
                    ("total", c.total_function),
                    ("label", c.total_label),
                    ("formula", c.formula),
                )
                if v
            }
            for c in self.columns
        ]
        if not self.header:
            out["header"] = False
        if self.totals:
            out["totals"] = True
        if not self.banded:
            out["banded"] = False
        if self.style != DEFAULT_STYLE:
            out["style"] = self.style
        if not self.filter_buttons:
            out["filter_buttons"] = False
        out.update(filters.state_to_dict(self.criteria, self.sort))
        return out

    @classmethod
    def from_dict(cls, data: dict) -> Table:
        criteria, sort = filters.state_from_dict(data)
        return cls(
            name=str(data["name"]),
            range=Range.parse(data["range"]),
            columns=tuple(
                Column(
                    str(c["name"]),
                    str(c.get("total", "")),
                    str(c.get("label", "")),
                    str(c.get("formula", "")),
                )
                for c in data["columns"]
            ),
            header=bool(data.get("header", True)),
            totals=bool(data.get("totals", False)),
            banded=bool(data.get("banded", True)),
            style=str(data.get("style", DEFAULT_STYLE)),
            filter_buttons=bool(data.get("filter_buttons", True)),
            criteria=criteria,
            sort=sort,
        )


def is_valid(table: Table) -> bool:
    rng = table.range
    return (
        bool(table.name)
        and rng.cols == len(table.columns)
        and table.data.rows >= 1
        and len({c.name.casefold() for c in table.columns}) == len(table.columns)
        and all(c.name for c in table.columns)
    )


# ------------------------------------------------------------- lookups


def find(wb, name: str):
    """(sheet, table) with this name (case-insensitive), or (None, None)."""
    folded = name.casefold()
    for sheet in wb.sheets:
        for table in sheet.tables:
            if table.name.casefold() == folded:
                return sheet, table
    return None, None


def table_at(sheet, row: int, col: int) -> Table | None:
    for table in sheet.tables:
        if table.contains(row, col):
            return table
    return None


def unique_name(wb, base: str = "Table") -> str:
    """Table1, Table2, … not used by tables or defined names."""
    i = 1
    while find(wb, f"{base}{i}")[1] is not None or _is_defined_name(wb, f"{base}{i}"):
        i += 1
    return f"{base}{i}"


def name_problem(wb, name: str, current: str | None = None) -> str | None:
    """Why `name` cannot name a table (None if it can)."""
    if not is_valid_name(name) or "." in name[:1]:
        return _("Table names start with a letter or “_” and contain no spaces")
    other = find(wb, name)[1]
    if other is not None and (current is None or other.name.casefold() != current.casefold()):
        return _("There is already a table called “{name}”").format(name=other.name)
    if _is_defined_name(wb, name):
        return _("“{name}” is already a defined name").format(name=name)
    return None


def _is_defined_name(wb, name: str) -> bool:
    """Defined in the workbook or any sheet (case-insensitive)."""
    key = name.casefold()
    return key in wb.names or any(key in sheet.names for sheet in wb.sheets)


def unique_column_name(names, base: str = "Column") -> str:
    """base, or base2, base3 …; plain 'Column' gets numbers from 1."""
    folded = {n.casefold() for n in names}
    if base != "Column" and base.casefold() not in folded:
        return base
    i = 1 if base == "Column" else 2
    while f"{base}{i}".casefold() in folded:
        i += 1
    return f"{base}{i}"


# ------------------------------------------------------------ resolving


def resolve(wb, sheet, row: int, col: int, ref: StructRef):
    """(sheet, Range) of a structured reference in (row, col) of `sheet`.
    Raises FormulaError: #REF!, or #VALUE! for [@…] outside the data rows."""
    if ref.table is None:
        table, home = table_at(sheet, row, col), sheet
    else:
        home, table = find(wb, ref.table)
    if table is None:
        raise FormulaError(REF)
    data = table.data
    items = ref.items
    if not items or items == ("#Data",):
        top, bottom = data.top, data.bottom
    elif items == ("#All",):
        top, bottom = table.range.top, table.range.bottom
    elif items == ("#Headers",):
        if not table.header:
            raise FormulaError(REF)
        top = bottom = table.range.top
    elif items == ("#Totals",):
        if not table.totals:
            raise FormulaError(REF)
        top = bottom = table.range.bottom
    elif items == ("#Headers", "#Data"):
        if not table.header:
            raise FormulaError(REF)
        top, bottom = table.range.top, data.bottom
    elif items == ("#Data", "#Totals"):
        if not table.totals:
            raise FormulaError(REF)
        top, bottom = data.top, table.range.bottom
    elif items == ("#This Row",):
        if home is not sheet or not data.top <= row <= data.bottom:
            raise FormulaError(VALUE)
        top = bottom = row
    else:
        raise FormulaError(REF)
    left, right = table.range.left, table.range.right
    if ref.first is not None:
        i = table.column_index(ref.first)
        j = i if ref.last is None else table.column_index(ref.last)
        if i is None or j is None:
            raise FormulaError(REF)
        left, right = table.range.left + min(i, j), table.range.left + max(i, j)
    return home, Range(top, left, bottom, right)


def bind(tree, sheet, row: int, col: int):
    """Give implicit references ([@Price]) their cell's table; mark references
    to the own table implicit so they show like Excel ([@Price], not Table1[@Price])."""
    table = table_at(sheet, row, col) if sheet.tables else None

    def fn(node):
        if not isinstance(node, StructRef):
            return None
        if node.table is None:
            return replace(node, table=table.name) if table is not None else None
        own = table is not None and node.table.casefold() == table.name.casefold()
        if own and not node.implicit:
            return replace(node, table=table.name, implicit=True)
        return None

    return transform(tree, fn)


# ------------------------------------------------------------ rewriting


def rename_table(tree, old: str, new: str):
    """References to table `old` (structured or the bare name) use `new`."""
    folded = old.casefold()

    def fn(node):
        if isinstance(node, StructRef) and (node.table or "").casefold() == folded:
            return replace(node, table=new)
        if isinstance(node, Name) and node.name.casefold() == folded:
            return Name(new)
        return None

    return transform(tree, fn)


def rename_column(tree, table: str, old: str, new: str):
    folded, old_folded = table.casefold(), old.casefold()

    def fn(node):
        if not isinstance(node, StructRef) or (node.table or "").casefold() != folded:
            return None
        changed = {}
        if node.first is not None and node.first.casefold() == old_folded:
            changed["first"] = new
        if node.last is not None and node.last.casefold() == old_folded:
            changed["last"] = new
        return replace(node, **changed) if changed else None

    return transform(tree, fn)


def to_references(tree, wb, sheet, row: int, col: int, table: str):
    """Replace structured references to `table` with plain ones: [@Price] -> $B5."""
    folded = table.casefold()

    def fn(node):
        if isinstance(node, Name) and node.name.casefold() == folded:
            if node.name.casefold() in wb.names:
                return None  # a defined name of the same name wins
            node = StructRef(table)  # the bare table name: its data
        if not isinstance(node, StructRef) or (node.table or "").casefold() != folded:
            return None
        try:
            home, rng = resolve(wb, sheet, row, col, node)
        except FormulaError as e:
            return ErrorLit(e.error)
        name = None if home is sheet else home.name
        if node.items == ("#This Row",):
            if rng.is_cell:
                return Ref(name, rng.top, rng.left, False, True)
            return Area(name, rng.top, rng.left, rng.bottom, rng.right, False, True, False, True)
        if rng.is_cell:
            return Ref(name, rng.top, rng.left, True, True)
        return Area(name, rng.top, rng.left, rng.bottom, rng.right, True, True, True, True)

    return transform(tree, fn)


def calculated_formula(column: Column, row_offset: int) -> str | None:
    """Raw formula of a calculated column `row_offset` rows below the first data row."""
    if not column.formula:
        return None
    try:
        tree = parse_formula("=" + column.formula)
    except ParseError:
        return None
    return to_formula(shift_for_copy(tree, row_offset, 0))


def totals_formula(table: Table, column: Column) -> str | None:
    number = TOTAL_FUNCTIONS.get(column.total_function)
    if number is None:
        return None
    ref = StructRef(table.name, (), column.name)
    return f"=SUBTOTAL({number},{to_formula(ref)[1:]})"


# ---------------------------------------------------- structure changes


def _new_names(columns, count: int) -> list[str]:
    names = [c.name for c in columns]
    out = []
    for _ in range(count):
        name = unique_column_name(names + out)
        out.append(name)
    return out


def insert_lines(tables: list[Table], axis: Axis, index: int, count: int):
    """Tables move, or grow when lines land inside (below the header, left of
    the right edge). Returns (tables, {name: [(row, col, header text)]} of new
    columns)."""
    out, headers = [], {}
    for table in tables:
        start, end = axis.span(table.range)
        span = insert_span(start, end, index, count, axis.limit - 1, "drop")
        if span == (start, end):
            out.append(table)
            continue
        if axis == Axis.COL and start < index <= end:  # new columns inside
            pos = index - table.range.left
            names = _new_names(table.columns, count)
            columns = table.columns[:pos] + tuple(Column(n) for n in names) + table.columns[pos:]
            left = table.range.left
            criteria = filters.shift_criteria(table.criteria, axis, left, index, count, False)
            table = replace(table, columns=columns, criteria=criteria, sort=None)
            if table.header:
                headers[table.name] = [(table.range.top, index + k, n) for k, n in enumerate(names)]
        if span is not None:  # else pushed off the sheet
            out.append(replace(table, range=axis.with_span(table.range, *span)))
    return out, headers


def delete_lines(tables: list[Table], axis: Axis, index: int, count: int) -> list[Table]:
    """Tables shrink; deleting a header/totals row drops it; tables without
    columns or data rows disappear."""
    last = index + count - 1
    out = []
    for table in tables:
        start, end = axis.span(table.range)
        span = delete_span(start, end, index, count)
        if span is None:
            continue
        if index > end:
            out.append(table)
            continue
        if last < start:
            out.append(replace(table, range=axis.with_span(table.range, *span)))
            continue
        lo, hi = max(start, index), min(end, last)
        changes = {}
        if axis == Axis.COL:
            a, b = lo - table.range.left, hi - table.range.left
            changes["columns"] = table.columns[:a] + table.columns[b + 1 :]
            changes["criteria"] = filters.shift_criteria(
                table.criteria, axis, table.range.left, index, count, True
            )
            changes["sort"] = None
        else:
            if table.header and index <= start:
                changes["header"] = False
            if table.totals and last >= end:
                changes["totals"] = False
        new = replace(table, range=axis.with_span(table.range, *span), **changes)
        if new.columns and new.data.rows >= 1:
            out.append(new)
    return out


def move(src_tables, src: Range, dst_tables, drow: int, dcol: int, same_sheet: bool):
    """Tables fully inside src move; other tables overlapping dst are removed."""
    return move_list(
        src_tables,
        src,
        dst_tables,
        drow,
        dcol,
        same_sheet,
        moves=lambda t: src.intersect(t.range) == t.range,
        shift=lambda t: replace(t, range=t.range.shifted(drow, dcol)),
        blocked=lambda t, dst: t.range.intersect(dst) is not None,
    )


# ----------------------------------------------------------- appearance


def _row_fills(table: Table) -> dict[int, str]:
    """{row: background} painted by the table style."""
    from .table_styles import look

    style = look(table.style)
    out: dict[int, str] = {}
    data = table.data
    for r in range(data.top, data.bottom + 1):
        banded = table.banded and (r - data.top) % 2 == 0 and style.band_bg
        bg = style.band_bg if banded else style.body_bg
        if bg:
            out[r] = bg
    if table.header and style.header_bg:
        out[table.range.top] = style.header_bg
    return out


def fills(table: Table) -> list[tuple[Range, str]]:
    """(row range, background colour) the table's style paints."""
    rng = table.range
    return [(Range(r, rng.left, r, rng.right), bg) for r, bg in sorted(_row_fills(table).items())]


def row_lines(table: Table) -> list[tuple[int, str]]:
    """(row, colour) of style lines at a row's top edge (bottom + 1: below the table)."""
    from .table_styles import look

    style = look(table.style)
    rng, data = table.range, table.data
    out = []
    if style.line:
        out += [(r, style.line) for r in range(data.top + 1, data.bottom + 1)]
    if style.outline:
        out += [(rng.top, style.outline), (rng.bottom + 1, style.outline)]
        if table.header:
            out.append((data.top, style.outline))
    if table.totals:
        out.append((rng.bottom, style.outline or style.header_bg or "#000000"))
    return out


def display_changes(sheet, region: Range) -> dict[tuple[int, int], dict]:
    """Per-cell style changes of the table look: bold header/totals, readable
    text on fills (unless the cell has its own colour)."""
    from .conditional import contrast_text
    from .table_styles import look

    out: dict[tuple[int, int], dict] = {}
    for table in sheet.tables:
        rng = table.range.intersect(region)
        if rng is None:
            continue
        style = look(table.style)
        row_fills = _row_fills(table)
        for r in range(rng.top, rng.bottom + 1):
            bold = r in (table.header_row, table.totals_row)
            bg = row_fills.get(r)
            fg = style.header_fg if r == table.header_row else style.body_fg
            if fg is None and bg is not None:
                fg = contrast_text(bg)
            if not bold and fg is None:
                continue
            for c in range(rng.left, rng.right + 1):
                change = {"bold": True} if bold else {}
                if fg is not None and sheet.style(r, c).fg is None:
                    change["fg"] = fg
                if change:
                    out[(r, c)] = change
    return out


# -------------------------------------------------------------- copying


def column_map(wb) -> dict[str, tuple[str, ...]]:
    """{casefolded table name: column names} for shifting copied formulas."""
    return {
        table.name.casefold(): tuple(c.name for c in table.columns)
        for sheet in wb.sheets
        for table in sheet.tables
    }


def explicit_raw(cell) -> str:
    """Raw text with table references written out ([@Price] -> Table1[@Price])."""
    if cell.formula is None or "[" not in cell.raw:
        return cell.raw
    found = []

    def fn(node):
        if isinstance(node, StructRef) and node.implicit and node.table is not None:
            found.append(node)
            return replace(node, implicit=False)
        return None

    tree = transform(cell.formula, fn)
    return to_formula(tree) if found else cell.raw
