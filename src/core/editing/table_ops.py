"""Table operations (GTK-free): create, options, convert to range, typing
into or next to a table. Each returns an undoable command."""

from dataclasses import replace

from ..features import tables
from ..formula import ParseError, parse_formula, to_formula
from ..formula.refshift import shift_for_copy
from ..model.address import MAX_COLS, MAX_ROWS, Axis, Range
from ..model.sheet import DEFAULT_STYLE, Content, Sheet
from ..model.values import is_number
from ..presentation.formatting import format_value
from ..presentation.userinput import literal_raw
from .clipboard import clip_to_used
from .commands import (
    Command,
    InsertLines,
    OperationError,
    RenameTable,
    RenameTableColumn,
    SetCells,
    SetTables,
    Transaction,
)


def with_table(sheet: Sheet, old, new, current: list | None = None) -> list:
    """Sheet's tables (or `current`) with `old` replaced by `new`."""
    return [new if t is old else t for t in (sheet.tables if current is None else current)]


def _after_row_insert(current: list, index: int) -> list:
    """`current` after inserting a row at `index` earlier in the same
    transaction (SetTables replaces the whole list; must not restore
    pre-insert ranges)."""
    return tables.insert_lines(current, Axis.ROW, index, 1)[0]


def table_input(sheet: Sheet, r: int, c: int, raw: str, style, command) -> Command | None:
    """Input in a header cell renames its column, right below/right of the
    table grows it, a formula in an empty column makes a calculated column.
    None: just `command` (sets the cell)."""
    table = tables.table_at(sheet, r, c)
    if table is not None and table.header and r == table.range.top:
        return _rename_header(sheet, table, r, c, raw, style)
    if table is not None:
        return _make_calculated_column(sheet, table, r, c, raw, command)
    if not raw:
        return None
    for table in sheet.tables:
        grown = _grown_by_row(table, r, c) or _grown_by_column(table, r, c, raw)
        if grown is None or any(
            t is not table and t.range.intersect(grown.range) for t in sheet.tables
        ):
            continue
        return _grow_table(sheet, table, grown, r, c, command)
    return None


def _rename_header(sheet: Sheet, table, r: int, c: int, raw: str, style) -> Command:
    """Keeps column names unique."""
    j = c - table.range.left
    old = table.columns[j].name
    others = [col.name for i, col in enumerate(table.columns) if i != j]
    text = raw[1:] if raw.startswith("'") else raw
    new = tables.unique_column_name(others, text or "Column")
    cells = SetCells(sheet, {(r, c): Content(literal_raw(new), style)})
    if new == old:
        return Transaction([cells], "Edit Cell")
    return Transaction([cells, RenameTableColumn(table.name, old, new)], "Rename Column")


def _grown_by_row(table, r: int, c: int):
    """Table with one more data row if (r, c) lies right below it."""
    rng = table.range
    if not table.totals and r == rng.bottom + 1 and rng.left <= c <= rng.right:
        return replace(table, range=Range(rng.top, rng.left, rng.bottom + 1, rng.right))
    return None


def _grown_by_column(table, r: int, c: int, raw: str):
    """Table with one more column if (r, c) lies right of it (a header cell
    input names it)."""
    rng = table.range
    if not (c == rng.right + 1 and rng.top <= r <= table.data.bottom and c < MAX_COLS):
        return None
    names = [col.name for col in table.columns]
    text = raw[1:] if raw.startswith("'") else raw
    is_header = table.header and r == rng.top
    name = tables.unique_column_name(names, text if is_header else "Column")
    return replace(
        table,
        range=Range(rng.top, rng.left, rng.bottom, rng.right + 1),
        columns=table.columns + (tables.Column(name),),
    )


def _grow_table(sheet: Sheet, table, grown, r: int, c: int, command) -> Command:
    """Input plus grown table: header cell for a new column, calculated
    column formulas for a new row."""
    rng = table.range
    commands: list[Command] = [SetTables(sheet, with_table(sheet, table, grown)), command]
    changes = {}
    if grown.columns != table.columns and grown.header:
        name = grown.columns[-1].name
        changes[(rng.top, c)] = Content(literal_raw(name), sheet.style(rng.top, c - 1))
    if grown.range.bottom != rng.bottom:  # new row: calculated columns
        for j, column in enumerate(grown.columns):
            cc = rng.left + j
            formula = tables.calculated_formula(column, r - grown.data.top)
            if formula is not None and cc != c and not sheet.raw(r, cc):
                changes[(r, cc)] = Content(formula, sheet.style(r - 1, cc))
    if changes:
        commands.append(SetCells(sheet, changes))
    return Transaction(commands, "Edit Cell")


def _make_calculated_column(sheet: Sheet, table, r: int, c: int, raw: str, command):
    """A formula typed into an otherwise empty column fills it and becomes
    its calculated formula."""
    data = table.data
    if not raw.startswith("=") or not data.top <= r <= data.bottom:
        return None
    j = c - table.range.left
    column = table.columns[j]
    if column.formula and tables.calculated_formula(column, r - data.top) == raw:
        return None
    if any(sheet.raw(rr, c) for rr in range(data.top, data.bottom + 1) if rr != r):
        return None
    try:
        base = shift_for_copy(parse_formula(raw), data.top - r, 0)
    except ParseError:
        return None
    columns = list(table.columns)
    columns[j] = replace(column, formula=to_formula(base)[1:])
    grown = replace(table, columns=tuple(columns))
    changes = {}
    for rr in range(data.top, data.bottom + 1):
        if rr != r:
            formula = tables.calculated_formula(columns[j], rr - data.top)
            changes[(rr, c)] = Content(formula, sheet.style(rr, c))
    return Transaction(
        [command, SetCells(sheet, changes), SetTables(sheet, with_table(sheet, table, grown))],
        "Calculated Column",
    )


def _table_range(sheet: Sheet, rng: Range) -> Range:
    """Whole columns/rows become their used part."""
    return clip_to_used(sheet, rng) if rng.is_full_cols or rng.is_full_rows else rng


def table_range_problem(sheet: Sheet, rng: Range) -> str | None:
    """User message why rng cannot become a table, else None."""
    rng = _table_range(sheet, rng)
    if any(t.range.intersect(rng) for t in sheet.tables):
        return _("The range overlaps another table")
    if sheet.merges_in(rng):
        return _("Tables cannot contain merged cells")
    return None


def create_table(
    wb, sheet: Sheet, rng: Range, has_header: bool = True, name: str | None = None
) -> tuple[Command, Range]:
    """`name` None: Table1, Table2, …. Without header, a header row is
    inserted above. Returns (command, table range)."""
    problem = table_range_problem(sheet, rng)
    if problem is None and name is not None:
        problem = tables.name_problem(wb, name)
    if problem is not None:
        raise OperationError(problem)
    rng = _table_range(sheet, rng)
    commands: list[Command] = []
    existing = sheet.tables
    if not has_header:
        if rng.bottom + 1 >= MAX_ROWS:
            raise OperationError(_("Not enough room for a header row"))
        commands.append(InsertLines(sheet, Axis.ROW, rng.top, 1, "Insert Header Row"))
        existing = _after_row_insert(existing, rng.top)
        rng = Range(rng.top, rng.left, rng.bottom + 1, rng.right)
    if rng.rows < 2:  # a header needs at least one data row
        rng = Range(rng.top, rng.left, rng.top + 1, rng.right)
    names: list[str] = []
    headers = {}
    for c in range(rng.left, rng.right + 1):
        cell = sheet.cell(rng.top, c) if has_header else None
        text = format_value(cell.value, cell.style.number_format) if cell is not None else ""
        column = tables.unique_column_name(names, text.strip() or "Column")
        names.append(column)
        if not has_header or sheet.raw(rng.top, c) != literal_raw(column):
            style = sheet.style(rng.top, c) if has_header else DEFAULT_STYLE
            headers[(rng.top, c)] = Content(literal_raw(column), style)
    if headers:
        commands.append(SetCells(sheet, headers))
    table = tables.Table(
        name or tables.unique_name(wb), rng, tuple(tables.Column(n) for n in names)
    )
    commands.append(SetTables(sheet, existing + [table]))
    return Transaction(commands, "Create Table"), rng


def set_table_options(
    sheet: Sheet,
    table,
    name: str,
    totals: bool,
    banded: bool,
    header: bool | None = None,
    style: str | None = None,
) -> Command | None:
    """header/style None: unchanged."""
    commands: list[Command] = []
    current = sheet.tables
    original = table
    if header is not None and header != table.header:
        table, current, header_commands = _switch_header(sheet, table, header, current)
        commands += header_commands
    new = replace(table, banded=banded, style=table.style if style is None else style)
    rng = table.range
    if totals and not table.totals:
        below = rng.bottom + 1
        if below >= MAX_ROWS:
            raise OperationError(_("Not enough room for a totals row"))
        occupied = any(sheet.raw(below, c) for c in range(rng.left, rng.right + 1)) or any(
            t.range.contains(below, rng.left) for t in sheet.tables
        )
        if occupied:
            commands.append(InsertLines(sheet, Axis.ROW, below, 1, "Insert Totals Row"))
            current = _after_row_insert(current, below)
        columns = list(new.columns)
        last = columns[-1]
        numeric = any(
            is_number(sheet.value(r, rng.right)) for r in range(table.data.top, rng.bottom + 1)
        )
        columns[-1] = replace(last, total_function="sum" if numeric else "count")
        if len(columns) > 1:
            columns[0] = replace(columns[0], total_label="Total", total_function="")
        new = replace(
            new,
            range=Range(rng.top, rng.left, below, rng.right),
            totals=True,
            columns=tuple(columns),
        )
        changes = {}
        for j, column in enumerate(new.columns):
            text = tables.totals_formula(new, column) or column.total_label
            if text:
                changes[(below, rng.left + j)] = Content(
                    literal_raw(text) if not text.startswith("=") else text
                )
        if changes:
            commands.append(SetCells(sheet, changes))
    elif not totals and table.totals:
        row = rng.bottom
        commands.append(
            SetCells(
                sheet,
                {(row, c): None for c in range(rng.left, rng.right + 1) if sheet.cell(row, c)},
            )
        )
        new = replace(new, range=Range(rng.top, rng.left, row - 1, rng.right), totals=False)
    if new != original:  # `table` may be the header-switched one inside `current`
        commands.append(SetTables(sheet, with_table(sheet, table, new, current)))
    if name != table.name:
        commands.append(RenameTable(table.name, name))
    return Transaction(commands, "Table Options") if commands else None


def _switch_header(sheet: Sheet, table, header: bool, current: list):
    """Returns (table, tables, commands). Off clears header cells (names stay
    with the columns); on writes them above, inserting a row if it is in use."""
    rng = table.range
    if not header:
        cells = {
            (rng.top, c): None for c in range(rng.left, rng.right + 1) if sheet.cell(rng.top, c)
        }
        shrunk = replace(
            table, header=False, range=Range(rng.top + 1, rng.left, rng.bottom, rng.right)
        )
        return shrunk, with_table(sheet, table, shrunk, current), [SetCells(sheet, cells)]
    commands: list[Command] = []
    above = rng.top - 1
    occupied = (
        above < 0
        or any(sheet.raw(above, c) for c in range(rng.left, rng.right + 1))
        or any(t is not table and t.range.contains(above, rng.left) for t in current)
    )
    if occupied:
        row = rng.top
        commands.append(InsertLines(sheet, Axis.ROW, row, 1, "Insert Header Row"))
        current = _after_row_insert(current, row)
        table = next(t for t in current if t.name == table.name)
        rng = table.range
        above = row
    grown = replace(table, header=True, range=Range(above, rng.left, rng.bottom, rng.right))
    names = {
        (above, rng.left + j): Content(literal_raw(col.name)) for j, col in enumerate(table.columns)
    }
    commands.append(SetCells(sheet, names))
    return grown, with_table(sheet, table, grown, current), commands


def convert_to_range(wb, sheet: Sheet, table) -> Command:
    """Structured references to the table become plain references."""
    commands: list[Command] = []
    folded = table.name.casefold()
    for s in wb.sheets:
        changes = {}
        for (r, c), cell in s.cells.items():
            if cell.formula is None or (folded not in cell.raw.casefold() and "[" not in cell.raw):
                continue
            tree = tables.to_references(cell.formula, wb, s, r, c, table.name)
            if tree != cell.formula:
                changes[(r, c)] = Content(to_formula(tree), cell.style)
        if changes:
            commands.append(SetCells(s, changes))
    commands.append(SetTables(sheet, [t for t in sheet.tables if t is not table]))
    return Transaction(commands, "Convert to Range")
