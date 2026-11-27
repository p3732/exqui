"""Workbook-level operations (GTK-free): sheets, charts and defined names,
user intent -> undoable command.

Like core.sheet_ops for cells: functions return a Command, or raise
OperationError with a message for the user (protection, last sheet, ...).
"""

from dataclasses import replace

from ..features import drawings, pivots, protection, scenarios, tables
from ..features.names import DefinedName, is_valid_name
from ..features.scenarios import Scenario
from ..model.address import cell_name
from ..model.sheet import DEFAULT_STYLE, Sheet
from ..model.workbook import Workbook
from ..presentation.userinput import literal_raw, value_raw
from .commands import (
    AddSheet,
    Command,
    HideSheet,
    MoveNameScope,
    MoveSheet,
    OperationError,
    RemoveSheet,
    RenameName,
    SetCells,
    SetDrawings,
    SetName,
    SetPivots,
    Transaction,
)


def _check_structure(wb: Workbook, operation: str) -> None:
    message = protection.structure_blocked(wb, operation)
    if message is not None:
        raise OperationError(message)


def _check_stays_visible(wb: Workbook, sheet: Sheet) -> None:
    if wb.visible_sheets() == [sheet]:
        raise OperationError(_("At least one sheet must stay visible"))


def delete_sheet(wb: Workbook, sheet: Sheet) -> Command:
    _check_structure(wb, "delete_sheet")
    if len(wb.sheets) <= 1:
        raise OperationError(_("A workbook needs at least one sheet"))
    _check_stays_visible(wb, sheet)
    return RemoveSheet(sheet)


def hide_sheet(wb: Workbook, sheet: Sheet) -> Command:
    _check_stays_visible(wb, sheet)
    return HideSheet(sheet)


def move_sheet_to_tab(wb: Workbook, sheet: Sheet, position: int) -> Command | None:
    """Move `sheet` to tab `position`; tabs count visible sheets only,
    hidden ones keep their place. None if it is there already."""
    _check_structure(wb, "move_sheet")
    others = [s for s in wb.visible_sheets() if s is not sheet]
    order = [s for s in wb.sheets if s is not sheet]
    if position < len(others):
        index = order.index(others[position])
    else:
        index = order.index(others[-1]) + 1
    return MoveSheet(sheet, index) if wb.sheets.index(sheet) != index else None


def chart_to_sheet(wb: Workbook, sheet: Sheet, index: int) -> tuple[Command, Sheet]:
    """Move chart drawing `index` of `sheet` to a new chart sheet after it.
    Returns the command and the new sheet."""
    _check_structure(wb, "add_sheet")
    drawing = sheet.drawings[index]
    # untranslated default name, like "Sheet"
    chart_sheet = Sheet(wb.unique_sheet_name("Chart"))
    chart_sheet.chart = drawing.chart
    remaining = [d for i, d in enumerate(sheet.drawings) if i != index]
    command = Transaction(
        [SetDrawings(sheet, remaining), AddSheet(chart_sheet, wb.sheets.index(sheet) + 1)],
        "Move Chart to Own Sheet",
    )
    return command, chart_sheet


def chart_to_worksheet(
    wb: Workbook, chart_sheet: Sheet, target: Sheet, row: int, col: int, size: tuple
) -> Command:
    """Move a chart sheet's chart onto worksheet `target` at (row, col) with
    size (width, height) in px, removing the chart sheet."""
    _check_structure(wb, "delete_sheet")
    message = protection.blocked(target, "drawing")
    if message is not None:
        raise OperationError(message)
    x, y = target.cols.position(col), target.rows.position(row)
    anchor = drawings.anchored(target, x, y, *size)
    drawing = drawings.Drawing(anchor, None, chart_sheet.name, chart=chart_sheet.chart)
    return Transaction(
        [SetDrawings(target, [*target.drawings, drawing]), RemoveSheet(chart_sheet)],
        "Move Chart to Sheet",
    )


# ------------------------------------------------------------ defined names


def name_problem(
    wb: Workbook, name: str, scope: Sheet | None, editing: DefinedName | None = None
) -> str | None:
    """Problem with a new spelling: "invalid", "taken" (by another name of
    the scope, or a table) or None;
    `editing`: the name being changed, which may keep its spelling."""
    if not is_valid_name(name):
        return "invalid"
    existing = (wb.names if scope is None else scope.names).get(name.casefold())
    if existing is not None and existing is not editing:
        return "taken"
    if tables.find(wb, name)[1] is not None:
        return "taken"
    return None


def edit_name(
    old_scope: Sheet | None,
    old: DefinedName,
    name: str,
    target,
    scope: Sheet | None,
    comment: str,
) -> Command | None:
    """Change name `old` of `old_scope` to name/target/scope/comment as one
    undo step; formulas using it follow renames and scope changes. None if
    nothing changes."""
    label = "Edit Name"
    commands: list[Command] = []
    if old_scope is not scope:
        commands.append(MoveNameScope(old.name, old_scope, scope))
    if name != old.name:
        commands.append(RenameName(old.name, name, label, scope))
    if old_scope is not scope or target != old.target or comment != old.comment:
        commands.append(SetName(name, target, label, scope, old.hidden, comment))
    return Transaction(commands, label) if commands else None


# --------------------------------------------------------------- scenarios


def show_scenario(sheet: Sheet, scenario: Scenario) -> Command:
    """Write the scenario's values into its cells (their styles stay)."""
    changes = {pos: (raw, sheet.style(*pos)) for pos, raw in scenario.cells}
    return SetCells(sheet, changes, "Show Scenario")


def _results_with(wb, sheet: Sheet, scenario: Scenario | None, results) -> list:
    """Values of the result cells (sheet, row, col) with the scenario's
    values applied (None: as they are). The workbook is restored and the
    undo history is not touched."""
    inverse = show_scenario(sheet, scenario).apply(wb) if scenario is not None else None
    wb.settle()
    values = [s.value(r, c) for s, r, c in results]
    if inverse is not None:
        inverse.apply(wb)
        wb.settle()
    return values


def scenario_summary(wb, sheet: Sheet, shown: list, results: list) -> tuple[Command, Sheet]:
    """A new sheet after `sheet` comparing the scenarios: their changing cells
    and the values of the result cells (sheet, row, col) under each. Returns
    the command adding it and the sheet."""
    _check_structure(wb, "add_sheet")
    report = Sheet(wb.unique_sheet_name("Scenario Summary"))
    changing: list[tuple[int, int]] = []
    for s in shown:
        changing += [p for p in s.positions if p not in changing]
    current = {pos: sheet.value(*pos) for pos in changing}
    columns = [(_("Current Values"), current, _results_with(wb, sheet, None, results))]
    for s in shown:
        values = dict(current)
        values.update({pos: scenarios.value_of(raw) for pos, raw in s.cells})
        columns.append((s.name, values, _results_with(wb, sheet, s, results)))

    bold = DEFAULT_STYLE.with_(bold=True)
    cells: dict = {(0, 0): (literal_raw(_("Scenario Summary")), bold)}
    for i, (title, _values, _res) in enumerate(columns):
        cells[(1, 2 + i)] = (literal_raw(title), bold)
    row = 2
    cells[(row, 0)] = (literal_raw(_("Changing Cells:")), bold)
    for pos in changing:
        row += 1
        cells[(row, 1)] = (literal_raw(cell_name(*pos)), DEFAULT_STYLE)
        for i, (_title, values, _res) in enumerate(columns):
            cells[(row, 2 + i)] = (value_raw(values.get(pos)), DEFAULT_STYLE)
    if results:
        row += 1
        cells[(row, 0)] = (literal_raw(_("Result Cells:")), bold)
        for k, (s, r, c) in enumerate(results):
            row += 1
            label = cell_name(r, c) if s is sheet else f"{s.name}!{cell_name(r, c)}"
            cells[(row, 1)] = (literal_raw(label), DEFAULT_STYLE)
            for i, (_title, _values, res) in enumerate(columns):
                cells[(row, 2 + i)] = (value_raw(res[k]), DEFAULT_STYLE)
    row += 2
    note = _("Current Values: the changing cells when the report was created.")
    cells[(row, 0)] = (literal_raw(note), DEFAULT_STYLE)
    report.cols.set_size(0, 150)
    command = Transaction(
        [AddSheet(report, wb.sheets.index(sheet) + 1), SetCells(report, cells)],
        "Scenario Summary",
    )
    return command, report


# ------------------------------------------------------------ pivot tables


def refresh_pivots(wb: Workbook, names=None) -> list[str]:
    """Recompute pivot tables (all, or those named) and write their output
    cells without undo steps, like recalculated results. Returns the names of
    pivots that could not be shown (source unreadable, or other content in
    the way of a grown output)."""
    problems = []
    changed = False
    for sheet in wb.sheets:
        for pivot in list(sheet.pivots):
            if names is not None and pivot.name not in names:
                continue
            cells = pivots.compute(wb, pivot)
            result = None if cells is None else pivots.refresh_changes(sheet, pivot, cells)
            if result is None:
                problems.append(pivot.name)
                continue
            changes, area = result
            changes = {p: c for p, c in changes.items() if sheet.content(*p) != c}
            if changes:
                SetCells(sheet, changes).apply(wb)  # inverse dropped: not an undo step
                changed = True
            if area != pivot.area:
                sheet.pivots = [replace(p, area=area) if p is pivot else p for p in sheet.pivots]
                changed = True
    if changed:
        wb.flush()
    return problems


def delete_pivot(sheet: Sheet, pivot) -> Command:
    """Remove the pivot and clear its output (one undo step)."""
    _check_pivot_permission(sheet)
    remaining = [p for p in sheet.pivots if p is not pivot]
    commands: list[Command] = [SetPivots(sheet, remaining, "Delete Pivot Table")]
    if pivot.area is not None:
        commands.append(SetCells(sheet, dict.fromkeys(pivot.area.cells())))
    return Transaction(commands, "Delete Pivot Table")


def _check_pivot_permission(sheet: Sheet) -> None:
    message = protection.blocked(sheet, "pivot")
    if message is not None:
        raise OperationError(message)


def add_pivot(wb: Workbook, sheet: Sheet, pivot, new_sheet: bool) -> tuple[Command, Sheet]:
    """Add the pivot to `sheet` at its anchor, or to a new sheet after it
    (anchor A1). Returns the command and the sheet showing the pivot; its
    output appears with the next refresh_pivots()."""
    if new_sheet:
        _check_structure(wb, "add_sheet")
        target = Sheet(wb.unique_sheet_name("Pivot"))
        placed = replace(pivot, anchor=(0, 0), area=None)
        command = Transaction(
            [AddSheet(target, wb.sheets.index(sheet) + 1), SetPivots(target, [placed])],
            "Insert Pivot Table",
        )
        return command, target
    _check_pivot_permission(sheet)
    return SetPivots(sheet, [*sheet.pivots, pivot], "Insert Pivot Table"), sheet


def change_pivot(sheet: Sheet, old, new) -> Command:
    """Replace a pivot's definition; its last output area is kept so the
    next refresh clears what the new output no longer covers."""
    _check_pivot_permission(sheet)
    new = replace(new, area=old.area)
    return SetPivots(sheet, [new if p is old else p for p in sheet.pivots], "Edit Pivot Table")
