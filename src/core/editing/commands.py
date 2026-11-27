"""Undoable commands. Each Command.apply() mutates the workbook and returns
its inverse command; the UndoStack keeps those inverses."""

import itertools
from typing import TYPE_CHECKING

from gi.repository import GObject

from ..features.filters import filtered_rows
from ..model.address import Axis
from ..model.sheet import Content
from ..positioning.positioned import snapshot

if TYPE_CHECKING:
    from ..model.sheet import Sheet
    from ..model.workbook import Workbook


class Command:
    label = ""

    def apply(self, wb: Workbook) -> Command:  # pragma: no cover - interface
        raise NotImplementedError


class OperationError(ValueError):
    """User operation that cannot become a command; the message is shown to the user."""


class Transaction(Command):
    def __init__(self, commands: list[Command], label: str = ""):
        self.commands = commands
        self.label = label

    def apply(self, wb: Workbook) -> Command:
        inverses = [c.apply(wb) for c in self.commands]
        return Transaction(inverses[::-1], self.label)


class SetCells(Command):
    """Set raw content and style of cells; None clears a cell.

    Plain (raw, style[, fallback]) tuples are accepted as contents too."""

    _EMPTY = Content("")

    def __init__(
        self, sheet: Sheet, changes: dict[tuple[int, int], Content | tuple | None], label: str = ""
    ):
        self.sheet = sheet
        self.changes = {pos: None if c is None else Content(*c) for pos, c in changes.items()}
        self.label = label

    def apply(self, wb: Workbook) -> Command:
        old: dict[tuple[int, int], Content | None] = {}
        for (r, c), content in self.changes.items():
            old[(r, c)] = self.sheet.content(r, c)
            content = content or self._EMPTY
            wb.set_cell(self.sheet, r, c, content.raw, content.style, content.fallback)
        return SetCells(self.sheet, old, self.label)


class SetSizes(Command):
    def __init__(self, sheet: Sheet, axis: Axis, sizes: dict[int, int | None], label: str = ""):
        self.sheet, self.axis, self.sizes, self.label = sheet, Axis(axis), sizes, label

    def apply(self, wb: Workbook) -> Command:
        old = {i: wb.set_size(self.sheet, self.axis, i, size) for i, size in self.sizes.items()}
        return SetSizes(self.sheet, self.axis, old, self.label)


def _restore_formulas(rewritten: dict) -> list[Command]:
    """Commands restoring the old text of rewritten formulas."""
    by_sheet: dict[Sheet, dict[tuple[int, int], str]] = {}
    for (sheet, r, c), raw in rewritten.items():
        by_sheet.setdefault(sheet, {})[(r, c)] = raw
    return [_RestoreRaw(sheet, raws) for sheet, raws in by_sheet.items()]


class _RestoreRaw(Command):
    """Set the raw text of cells while keeping their current style."""

    def __init__(self, sheet: Sheet, raws: dict[tuple[int, int], str]):
        self.sheet, self.raws = sheet, raws

    def apply(self, wb: Workbook) -> Command:
        old = {}
        for (r, c), raw in self.raws.items():
            old[(r, c)] = self.sheet.raw(r, c)
            wb.set_cell(self.sheet, r, c, raw, self.sheet.style(r, c))
        return _RestoreRaw(self.sheet, old)


def _snapshot(wb: Workbook, label: str, *sheets: Sheet) -> list[Command]:
    """Commands restoring the sheets' current position-bound attributes (core.positioned)."""
    return [SetSheetAttr(s, attr, value, label) for s, attr, value in snapshot(wb, *sheets)]


def _line_state(sheet: Sheet, axis: Axis, label: str) -> list[Command]:
    """Commands restoring the current hidden, filtered and locked lines."""
    lines = sheet.lines(axis)
    return [
        SetFiltered(sheet, sheet.rows.filtered, label),
        SetHidden(sheet, axis, lines.hidden, label),
        SetLineLocks(sheet, axis, lines.lock, lines.locks, label),
    ]


class InsertLines(Command):
    def __init__(self, sheet: Sheet, axis: Axis, index: int, count: int, label: str = ""):
        self.sheet, self.axis, self.index, self.count = sheet, Axis(axis), index, count
        self.label = label or f"Insert {self.axis.plural}"

    def apply(self, wb: Workbook) -> Command:
        state = _snapshot(wb, self.label, self.sheet) + _line_state(
            self.sheet, self.axis, self.label
        )
        rewritten, names_old, table_cells = wb.insert_lines(
            self.sheet, self.axis, self.index, self.count
        )
        # headers / calculated formulas of new table lines; undo clears them first
        filled = [SetCells(self.sheet, table_cells).apply(wb)] if table_cells else []
        return Transaction(
            filled
            + [DeleteLines(self.sheet, self.axis, self.index, self.count, self.label)]
            + _restore(rewritten, names_old)
            + state,
            self.label,
        )


class DeleteLines(Command):
    def __init__(self, sheet: Sheet, axis: Axis, index: int, count: int, label: str = ""):
        self.sheet, self.axis, self.index, self.count = sheet, Axis(axis), index, count
        self.label = label or f"Delete {self.axis.plural}"

    def apply(self, wb: Workbook) -> Command:
        state = _snapshot(wb, self.label, self.sheet) + _line_state(
            self.sheet, self.axis, self.label
        )
        removed, sizes, rewritten, names_old, freeze = wb.delete_lines(
            self.sheet, self.axis, self.index, self.count
        )
        commands: list[Command] = [
            InsertLines(self.sheet, self.axis, self.index, self.count, self.label),
            SetFreeze(self.sheet, *freeze),
        ]
        if sizes:
            commands.append(SetSizes(self.sheet, self.axis, dict(sizes)))
        if removed:
            commands.append(SetCells(self.sheet, dict(removed)))
        commands += _restore(rewritten, names_old) + state
        return Transaction(commands, self.label)


def _restore(rewritten: dict, names_old: dict) -> list[Command]:
    """Commands undoing reference rewrites in formulas and defined names."""
    return _restore_formulas(rewritten) + _restore_names(names_old)


def _restore_names(names_old: dict) -> list[Command]:
    """names_old: {(scope sheet or None, key): old DefinedName}."""
    return [SetName(d.name, d.target, scope=scope) for (scope, _k), d in names_old.items()]


class SetSheetAttr(Command):
    """Replace a sheet attribute; lists, dicts and sets are copied."""

    def __init__(self, sheet: Sheet, attr: str, value, label: str = ""):
        if isinstance(value, (list, dict, set)):
            value = type(value)(value)
        self.sheet, self.attr, self.value, self.label = sheet, attr, value, label

    def apply(self, wb: Workbook) -> Command:
        old = wb.set_sheet_attr(self.sheet, self.attr, self.value)
        return SetSheetAttr(self.sheet, self.attr, old, self.label)


class SetFreeze(Command):
    """Freeze the first `rows` rows and `cols` columns of a sheet (0 = none)."""

    def __init__(self, sheet: Sheet, rows: int, cols: int, label: str = "Freeze Panes"):
        self.sheet, self.rows, self.cols, self.label = sheet, rows, cols, label

    def apply(self, wb: Workbook) -> Command:
        old_rows, old_cols = wb.set_freeze(self.sheet, self.rows, self.cols)
        return SetFreeze(self.sheet, old_rows, old_cols, self.label)


class SetHidden(Command):
    """Replace the hidden rows or columns of a sheet."""

    def __init__(self, sheet: Sheet, axis: Axis, hidden, label: str = ""):
        self.sheet, self.axis, self.hidden = sheet, Axis(axis), set(hidden)
        self.label = label or f"Hide {self.axis.plural}"

    def apply(self, wb: Workbook) -> Command:
        old = wb.set_hidden_lines(self.sheet, self.axis, self.hidden)
        return SetHidden(self.sheet, self.axis, old, self.label)


class SetLineLocks(Command):
    """Replace the cell protection flags of rows or columns (LineSizes.lock/locks)."""

    def __init__(self, sheet: Sheet, axis: Axis, lock, locks: dict, label: str = ""):
        self.sheet, self.axis, self.lock, self.locks = sheet, Axis(axis), lock, dict(locks)
        self.label = label or "Protect Cells"

    def apply(self, wb: Workbook) -> Command:
        lock, locks = wb.set_line_locks(self.sheet, self.axis, self.lock, self.locks)
        return SetLineLocks(self.sheet, self.axis, lock, locks, self.label)


class HideSheet(SetSheetAttr):
    def __init__(self, sheet: Sheet, hidden: bool = True, label: str = ""):
        label = label or ("Hide Sheet" if hidden else "Show Sheet")
        super().__init__(sheet, "hidden", hidden, label)


class SetConditional(SetSheetAttr):
    """Replace the conditional formatting rules of a sheet."""

    def __init__(self, sheet: Sheet, rules: list, label: str = "Conditional Formatting"):
        super().__init__(sheet, "conditional", rules, label)


class SetValidation(SetSheetAttr):
    """Replace the data validation rules of a sheet."""

    def __init__(self, sheet: Sheet, rules: list, label: str = "Data Validation"):
        super().__init__(sheet, "validation", rules, label)


class SetNotes(SetSheetAttr):
    """Replace the notes of a sheet."""

    def __init__(self, sheet: Sheet, notes: dict, label: str = "Edit Note"):
        super().__init__(sheet, "notes", notes, label)


class SetAutoFilter(SetSheetAttr):
    """Replace the AutoFilter (filter buttons over a range)."""

    def __init__(self, sheet: Sheet, autofilter, label: str = "Filter"):
        super().__init__(sheet, "autofilter", autofilter, label)


class SetEditRanges(SetSheetAttr):
    """Replace the ranges editable on a protected sheet (core.protection.EditRange)."""

    def __init__(self, sheet: Sheet, edit_ranges: list, label: str = "Editable Ranges"):
        super().__init__(sheet, "edit_ranges", edit_ranges, label)


class SetScenarios(SetSheetAttr):
    """Replace the scenarios of a sheet (core.scenarios.Scenario)."""

    def __init__(self, sheet: Sheet, scenarios: list, label: str = "Scenarios"):
        super().__init__(sheet, "scenarios", scenarios, label)


class SetPivots(SetSheetAttr):
    """Replace the pivot table definitions of a sheet (core.pivots)."""

    def __init__(self, sheet: Sheet, pivots: list, label: str = "Pivot Table"):
        super().__init__(sheet, "pivots", pivots, label)


class SetSheetProtection(SetSheetAttr):
    """Protect or unprotect a sheet (core.protection.SheetProtection or None)."""

    def __init__(self, sheet: Sheet, protection, label: str = ""):
        label = label or ("Protect Sheet" if protection is not None else "Unprotect Sheet")
        super().__init__(sheet, "protection", protection, label)


class SetExternal(Command):
    """Replace the linked workbooks (core.external)."""

    def __init__(self, external: dict, label: str = "Update Links"):
        self.external, self.label = dict(external), label

    def apply(self, wb: Workbook) -> Command:
        return SetExternal(wb.set_external(self.external), self.label)


class SetWorkbookProtection(Command):
    """Protect or unprotect the workbook structure."""

    def __init__(self, protection, label: str = ""):
        self.protection = protection
        self.label = label or (
            "Protect Workbook" if protection is not None else "Unprotect Workbook"
        )

    def apply(self, wb: Workbook) -> Command:
        old = wb.set_workbook_protection(self.protection)
        return SetWorkbookProtection(old, self.label)


class SetFiltered(Command):
    """Replace the rows hidden by filters."""

    def __init__(self, sheet: Sheet, rows, label: str = "Filter"):
        self.sheet, self.rows, self.label = sheet, set(rows), label

    def apply(self, wb: Workbook) -> Command:
        old = wb.set_filtered(self.sheet, self.rows)
        return SetFiltered(self.sheet, old, self.label)


class ReapplyFilters(Command):
    """Hide the rows the sheet's filters do not match, by current values
    (formulas are recalculated first)."""

    def __init__(self, sheet: Sheet, label: str = "Filter"):
        self.sheet, self.label = sheet, label

    def apply(self, wb: Workbook) -> Command:

        wb.settle()
        old = wb.set_filtered(self.sheet, filtered_rows(self.sheet))
        return SetFiltered(self.sheet, old, self.label)


class SetTables(SetSheetAttr):
    """Replace the tables of a sheet."""

    def __init__(self, sheet: Sheet, tables: list, label: str = "Table"):
        super().__init__(sheet, "tables", tables, label)


class RenameTable(Command):
    """Rename a table and its uses in formulas."""

    def __init__(self, old: str, new: str, label: str = "Rename Table"):
        self.old, self.new, self.label = old, new, label

    def apply(self, wb: Workbook) -> Command:
        rewritten = wb.rename_table(self.old, self.new)
        return _UndoRename(self, lambda w: w.rename_table(self.new, self.old), rewritten)


class RenameTableColumn(Command):
    """Rename a table column and its uses in formulas."""

    def __init__(self, table: str, old: str, new: str, label: str = "Rename Column"):
        self.table, self.old, self.new, self.label = table, old, new, label

    def apply(self, wb: Workbook) -> Command:
        rewritten = wb.rename_table_column(self.table, self.old, self.new)
        return _UndoRename(
            self, lambda w: w.rename_table_column(self.table, self.new, self.old), rewritten
        )


class _UndoRename(Command):
    """Rename back and restore the exact old formula text; inverse is the rename."""

    def __init__(self, forward: Command, back, rewritten: dict):
        self.forward, self.back, self.rewritten = forward, back, rewritten
        self.label = forward.label

    def apply(self, wb: Workbook) -> Command:
        self.back(wb)
        for command in _restore_formulas(self.rewritten):
            command.apply(wb)
        return self.forward


class SetDrawings(SetSheetAttr):
    """Replace the objects above the cells (core.drawings) of a sheet."""

    def __init__(self, sheet: Sheet, drawings: list, label: str = "Edit Pictures"):
        super().__init__(sheet, "drawings", drawings, label)


class SetLinks(SetSheetAttr):
    """Replace the links of a sheet."""

    def __init__(self, sheet: Sheet, links: dict, label: str = "Edit Link"):
        super().__init__(sheet, "links", links, label)


class SetMerges(SetSheetAttr):
    """Replace the merged ranges of a sheet."""

    def __init__(self, sheet: Sheet, merges: list, label: str = "Merge Cells"):
        super().__init__(sheet, "merges", merges, label)


class MoveCells(Command):
    """Move a block and rewrite all references to it."""

    def __init__(
        self, src_sheet: Sheet, src, dst_sheet: Sheet, row: int, col: int, label: str = "Move Cells"
    ):
        self.src_sheet, self.src, self.dst_sheet = src_sheet, src, dst_sheet
        self.row, self.col, self.label = row, col, label

    def apply(self, wb: Workbook) -> Command:
        drow, dcol = self.row - self.src.top, self.col - self.src.left
        state = _snapshot(wb, self.label, self.src_sheet, self.dst_sheet)
        old_src, old_dst, rewritten, names_old = wb.move_cells(
            self.src_sheet, self.src, self.dst_sheet, drow, dcol
        )
        # restore both blocks; source last as it may overlap the destination
        return Transaction(
            [SetCells(self.dst_sheet, old_dst), SetCells(self.src_sheet, dict(old_src))]
            + _restore(rewritten, names_old)
            + state,
            self.label,
        )


class SetName(Command):
    """Define a name (target AST) or delete it (target None) in the workbook
    or sheet `scope`."""

    def __init__(
        self,
        name: str,
        target,
        label: str = "Define Name",
        scope: Sheet | None = None,
        hidden: bool = False,
        comment: str = "",
    ):
        self.name, self.target, self.label, self.scope = name, target, label, scope
        self.hidden, self.comment = hidden, comment

    def apply(self, wb: Workbook) -> Command:
        old = wb.define_name(self.name, self.target, self.scope, self.hidden, self.comment)
        if old is None:
            return SetName(self.name, None, self.label, self.scope)
        return SetName(old.name, old.target, self.label, self.scope, old.hidden, old.comment)


class RenameName(Command):
    def __init__(self, old: str, new: str, label: str = "Rename Name", scope: Sheet | None = None):
        self.old, self.new, self.label, self.scope = old, new, label, scope

    def apply(self, wb: Workbook) -> Command:
        wb.rename_name(self.old, self.new, self.scope)
        return RenameName(self.new, self.old, self.label, self.scope)


class MoveNameScope(Command):
    """Scope None: workbook. Rewrites the formulas that use it."""

    def __init__(
        self, name: str, old_scope: Sheet | None, new_scope: Sheet | None, label: str = "Edit Name"
    ):
        self.name, self.old_scope, self.new_scope, self.label = name, old_scope, new_scope, label

    def apply(self, wb: Workbook) -> Command:
        wb.move_name_scope(self.name, self.old_scope, self.new_scope)
        return MoveNameScope(self.name, self.new_scope, self.old_scope, self.label)


class AddSheet(Command):
    def __init__(self, sheet: Sheet, index: int, label: str = "Add Sheet"):
        self.sheet, self.index, self.label = sheet, index, label

    def apply(self, wb: Workbook) -> Command:
        wb.insert_sheet(self.sheet, self.index)
        return RemoveSheet(self.sheet, self.label)


class RemoveSheet(Command):
    def __init__(self, sheet: Sheet, label: str = "Delete Sheet"):
        self.sheet, self.label = sheet, label

    def apply(self, wb: Workbook) -> Command:
        rules = _snapshot(wb, self.label)  # rule formulas on every sheet
        index, rewritten, names_old = wb.remove_sheet(self.sheet)
        return Transaction(
            [AddSheet(self.sheet, index, self.label)] + _restore(rewritten, names_old) + rules,
            self.label,
        )


class RenameSheet(Command):
    def __init__(self, sheet: Sheet, name: str, label: str = "Rename Sheet"):
        self.sheet, self.name, self.label = sheet, name, label

    def apply(self, wb: Workbook) -> Command:
        old = wb.rename_sheet(self.sheet, self.name)
        return RenameSheet(self.sheet, old, self.label)


class MoveSheet(Command):
    def __init__(self, sheet: Sheet, index: int, label: str = "Move Sheet"):
        self.sheet, self.index, self.label = sheet, index, label

    def apply(self, wb: Workbook) -> Command:
        old = wb.move_sheet(self.sheet, self.index)
        return MoveSheet(self.sheet, old, self.label)


MAX_UNDO = 500  # undo steps kept; older ones are dropped (they may hold large data)


class UndoStack(GObject.Object):
    """Stacks of (id, label, inverse command). Ids identify document states.

    Signal "changed" after every change of the stacks or the saved state;
    the read-only properties can-undo, can-redo and modified notify when
    their value changes (bindable, e.g. to an action's "enabled")."""

    __gtype_name__ = "ExquiUndoStack"
    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self):
        super().__init__()
        self._ids = itertools.count(1)
        self._shown = (False, False, False)  # (can-undo, can-redo, modified) last notified
        self.clear()

    def clear(self) -> None:
        self._undo: list[tuple[int, str, Command]] = []
        self._redo: list[tuple[int, str, Command]] = []
        self._base = 0  # state before the oldest kept undo step
        self.saved_state = 0
        self._notify()

    @property
    def state(self) -> int:
        return self._undo[-1][0] if self._undo else self._base

    @GObject.Property(type=bool, default=False)
    def modified(self) -> bool:
        return self.state != self.saved_state

    def mark_saved(self) -> None:
        self.saved_state = self.state
        self._notify()

    @GObject.Property(type=bool, default=False)
    def can_undo(self) -> bool:
        return bool(self._undo)

    @GObject.Property(type=bool, default=False)
    def can_redo(self) -> bool:
        return bool(self._redo)

    def push(self, label: str, inverse: Command) -> None:
        self._undo.append((next(self._ids), label, inverse))
        self._redo.clear()
        if len(self._undo) > MAX_UNDO:
            # undoing the rest now ends in the dropped step's state
            self._base = self._undo.pop(0)[0]
        self._notify()

    def undo(self, wb: Workbook) -> bool:
        if not self._undo:
            return False
        sid, label, inverse = self._undo.pop()
        self._redo.append((sid, label, inverse.apply(wb)))
        self._notify()
        return True

    def redo(self, wb: Workbook) -> bool:
        if not self._redo:
            return False
        sid, label, command = self._redo.pop()
        self._undo.append((sid, label, command.apply(wb)))
        self._notify()
        return True

    def _notify(self) -> None:
        now = (self.can_undo, self.can_redo, self.modified)
        for name, old, new in zip(("can-undo", "can-redo", "modified"), self._shown, now):
            if old != new:
                self.notify(name)
        self._shown = now
        self.emit("changed")
