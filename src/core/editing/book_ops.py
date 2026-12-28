# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Workbook-level operations: user intent -> undoable command.

Functions return a Command or raise OperationError with a user message
(protection, last sheet, ...).
"""

from dataclasses import replace

from ..base.address import cell_name
from ..features import anchoring, pivots, protection_checks, scenarios
from ..model import tables
from ..model.drawing import Drawing
from ..model.names import DefinedName, is_valid_name
from ..model.operations import Operation, SheetOperation
from ..model.scenario import Scenario
from ..model.sheet import DEFAULT_STYLE, Sheet
from ..model.workbook import Workbook
from ..text.userinput import literal_raw, value_raw
from . import guards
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
from .document import Document


def _check_structure(wb: Workbook, operation: SheetOperation) -> None:
    message = protection_checks.structure_blocked(wb, operation)
    if message is not None:
        raise OperationError(message)


def _check_stays_visible(wb: Workbook, sheet: Sheet) -> None:
    if wb.visible_sheets() == [sheet]:
        raise OperationError(_("At least one sheet must stay visible"))


def delete_sheet(wb: Workbook, sheet: Sheet) -> Command:
    _check_structure(wb, SheetOperation.DELETE)
    if len(wb.sheets) <= 1:
        raise OperationError(_("A workbook needs at least one sheet"))
    _check_stays_visible(wb, sheet)
    return RemoveSheet(sheet)


def hide_sheet(wb: Workbook, sheet: Sheet) -> Command:
    _check_stays_visible(wb, sheet)
    return HideSheet(sheet)


def move_sheet_to_tab(
    wb: Workbook, sheet: Sheet, position: int, tabs: list[Sheet] | None = None
) -> Command | None:
    """Move `sheet` to tab `position`; `tabs` are the currently shown sheets,
    others keep their place. None if already there."""
    _check_structure(wb, SheetOperation.MOVE)
    others = [s for s in (tabs or wb.visible_sheets()) if s is not sheet]
    order = [s for s in wb.sheets if s is not sheet]
    if position < len(others):
        index = order.index(others[position])
    else:
        index = order.index(others[-1]) + 1
    return MoveSheet(sheet, index) if wb.sheets.index(sheet) != index else None


def chart_to_sheet(wb: Workbook, sheet: Sheet, index: int) -> tuple[Command, Sheet]:
    """Move chart drawing `index` of `sheet` to a new chart sheet after it
    -> (command, new sheet)."""
    _check_structure(wb, SheetOperation.ADD)
    drawing = sheet.drawings[index]
    # untranslated default name, like "Sheet"
    chart_sheet = Sheet(wb.unique_sheet_name("Chart"))
    chart_sheet.chart = drawing.chart
    remaining = [d for i, d in enumerate(sheet.drawings) if i != index]
    command = Transaction(
        [
            SetDrawings(sheet, remaining),
            AddSheet(chart_sheet, wb.sheets.index(sheet) + 1),
        ],
        "Move Chart to Own Sheet",
    )
    return command, chart_sheet


def chart_to_worksheet(
    wb: Workbook, chart_sheet: Sheet, target: Sheet, row: int, col: int, size: tuple
) -> Command:
    """Move a chart sheet's chart onto `target` at (row, col), size (w, h)
    px; removes the chart sheet."""
    _check_structure(wb, SheetOperation.DELETE)
    message = guards.blocked(target, Operation.DRAWING)
    if message is not None:
        raise OperationError(message)
    x, y = target.cols.position(col), target.rows.position(row)
    anchor = anchoring.anchored(target, x, y, *size)
    drawing = Drawing(anchor, None, chart_sheet.name, chart=chart_sheet.chart)
    return Transaction(
        [SetDrawings(target, [*target.drawings, drawing]), RemoveSheet(chart_sheet)],
        "Move Chart to Sheet",
    )


# ------------------------------------------------------------ defined names


def name_problem(
    wb: Workbook, name: str, scope: Sheet | None, editing: DefinedName | None = None
) -> str | None:
    """User message why `name` is not allowed in `scope` (invalid, taken by
    a name or table); None if allowed. `editing`: name being changed, may
    keep its spelling."""
    if not is_valid_name(name):
        return _(
            "Names start with a letter or “_”, contain no spaces and cannot look like a cell reference"
        )
    existing = (wb.names if scope is None else scope.names).get(name.casefold())
    if existing is not None and existing is not editing:
        return _("“{name}” is already a defined name").format(name=existing.name)
    table = tables.find(wb, name)[1]
    if table is not None:
        return _("There is already a table called “{name}”").format(name=table.name)
    return None


def edit_name(
    old_scope: Sheet | None,
    old: DefinedName,
    name: str,
    target,
    scope: Sheet | None,
    comment: str,
) -> Command | None:
    """Change `old` of `old_scope` to name/target/scope/comment in one undo
    step; formulas follow renames and scope changes. None if unchanged."""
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
    """Write scenario values into its cells, keeping styles."""
    changes = {pos: (raw, sheet.style(*pos)) for pos, raw in scenario.cells}
    return SetCells(sheet, changes, "Show Scenario")


def _results_with(doc: Document, sheet: Sheet, scenario: Scenario | None, results) -> list:
    """Result cell (sheet, row, col) values with scenario applied (None: as
    is); workbook restored, undo history untouched."""
    inverse = show_scenario(sheet, scenario).apply(doc) if scenario is not None else None
    doc.settle()
    values = [s.value(r, c) for s, r, c in results]
    if inverse is not None:
        inverse.apply(doc)
        doc.settle()
    return values


def scenario_summary(
    doc: Document, sheet: Sheet, shown: list, results: list
) -> tuple[Command, Sheet]:
    """New sheet after `sheet` comparing scenarios: changing cells and result
    cell (sheet, row, col) values under each -> (command, sheet)."""
    wb = doc.workbook
    _check_structure(wb, SheetOperation.ADD)
    report = Sheet(wb.unique_sheet_name("Scenario Summary"))
    changing: list[tuple[int, int]] = []
    for s in shown:
        changing += [p for p in s.positions if p not in changing]
    current = {pos: sheet.value(*pos) for pos in changing}
    columns = [(_("Current Values"), current, _results_with(doc, sheet, None, results))]
    for s in shown:
        values = dict(current)
        values.update({pos: scenarios.value_of(raw) for pos, raw in s.cells})
        columns.append((s.name, values, _results_with(doc, sheet, s, results)))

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


def refresh_pivots(doc: Document, names=None) -> list[str]:
    """Recompute pivots (all or named) and write output without undo steps,
    like recalculated results. Returns names of pivots not shown (source
    unreadable, or content blocking a grown output)."""
    wb = doc.workbook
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
            if doc.preview.touches(sheet, changes):
                doc.preview.confirm()  # taking it back later would restore old cells
            if changes:
                SetCells(sheet, changes).apply(doc)  # not an undo step
                changed = True
            if area != pivot.area:
                sheet.pivots = [replace(p, area=area) if p is pivot else p for p in sheet.pivots]
                changed = True
    if changed:
        doc.flush()
    return problems


def delete_pivot(sheet: Sheet, pivot) -> Command:
    """Remove pivot and clear its output in one undo step."""
    _check_pivot_permission(sheet)
    remaining = [p for p in sheet.pivots if p is not pivot]
    commands: list[Command] = [SetPivots(sheet, remaining, "Delete Pivot Table")]
    if pivot.area is not None:
        commands.append(SetCells(sheet, dict.fromkeys(pivot.area.cells())))
    return Transaction(commands, "Delete Pivot Table")


def _check_pivot_permission(sheet: Sheet) -> None:
    message = guards.blocked(sheet, Operation.PIVOT)
    if message is not None:
        raise OperationError(message)


def add_pivot(wb: Workbook, sheet: Sheet, pivot, new_sheet: bool) -> tuple[Command, Sheet]:
    """Add pivot to `sheet` at its anchor, or to a new sheet after it (at
    A1) -> (command, sheet showing it). Output appears on next
    refresh_pivots()."""
    if new_sheet:
        _check_structure(wb, SheetOperation.ADD)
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
    """Replace a pivot's definition; old output area kept so the next
    refresh clears what the new output no longer covers."""
    _check_pivot_permission(sheet)
    new = replace(new, area=old.area)
    return SetPivots(sheet, [new if p is old else p for p in sheet.pivots], "Edit Pivot Table")
