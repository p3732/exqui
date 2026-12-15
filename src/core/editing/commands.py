# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Undoable commands: Command.apply(document) mutates the workbook and returns
the inverse command; UndoStack keeps the inverses. After apply(),
Command.effect() is the change for other copies of the document."""

import itertools
from collections.abc import Callable
from difflib import SequenceMatcher
from typing import TYPE_CHECKING

from gi.repository import GObject

from ..base.address import Axis
from ..features.filters import filtered_rows
from ..model.sheet import Content
from ..registry.position_binding import snapshot

if TYPE_CHECKING:
    from ..model.sheet import Sheet
    from ..model.workbook import Workbook
    from .document import Document


class Command:
    label = ""

    def apply(self, doc: Document) -> Command:  # pragma: no cover - interface
        raise NotImplementedError

    def effect(self) -> Command:
        """After apply(): the change as commands depending only on the sheets,
        positions and indices they name."""
        return self


def _not_applied(command: Command):
    return RuntimeError(f"{type(command).__name__}.effect() before apply()")


class OperationError(ValueError):
    """User operation that cannot become a command; message is for the user."""


def _apply_all(commands, doc: Document) -> list[Command]:
    """Inverses in apply order; on failure, the applied ones are undone."""
    inverses = []
    try:
        for command in commands:
            inverses.append(command.apply(doc))
    except BaseException:
        for inverse in reversed(inverses):
            inverse.apply(doc)
        raise
    return inverses


class Transaction(Command):
    """Apply list of commands, or none on failure."""

    def __init__(self, commands: list[Command], label: str = ""):
        self.commands = commands
        self.label = label

    def apply(self, doc: Document) -> Command:
        return Transaction(_apply_all(self.commands, doc)[::-1], self.label)

    def effect(self) -> Command:
        return Transaction([c.effect() for c in self.commands], self.label)


class Chain(Command):
    """Commands built while applying, each from the state the previous ones left:
    one step for changes whose later parts depend on earlier ones. On failure,
    earlier ones are undone."""

    def __init__(self, builders: list[Callable[[], Command | None]], label: str = ""):
        self.builders = builders
        self.label = label
        self._built: list[Command] | None = None

    def apply(self, doc: Document) -> Command:
        built = []

        def build_all():
            for build in self.builders:
                command = build()
                if command is not None:
                    built.append(command)
                    yield command

        inverses = _apply_all(build_all(), doc)
        self._built = built
        return Transaction(inverses[::-1], self.label)

    def effect(self) -> Command:
        if self._built is None:
            raise _not_applied(self)
        return Transaction([c.effect() for c in self._built], self.label)


class SetCells(Command):
    """Set raw content and style of cells; None clears. Contents may also be
    (raw, style[, fallback]) tuples."""

    _EMPTY = Content("")

    def __init__(
        self, sheet: Sheet, changes: dict[tuple[int, int], Content | tuple | None], label: str = ""
    ):
        self.sheet = sheet
        self.changes = {pos: None if c is None else Content(*c) for pos, c in changes.items()}
        self.label = label

    def apply(self, doc: Document) -> Command:
        old: dict[tuple[int, int], Content | None] = {}
        for (r, c), content in self.changes.items():
            old[(r, c)] = self.sheet.content(r, c)
            content = content or self._EMPTY
            doc.workbook.set_cell(self.sheet, r, c, content.raw, content.style, content.fallback)
        return SetCells(self.sheet, old, self.label)


class SetSizes(Command):
    def __init__(self, sheet: Sheet, axis: Axis, sizes: dict[int, int | None], label: str = ""):
        self.sheet, self.axis, self.sizes, self.label = sheet, Axis(axis), sizes, label

    def apply(self, doc: Document) -> Command:
        old = {
            i: doc.workbook.set_size(self.sheet, self.axis, i, size)
            for i, size in self.sizes.items()
        }
        return SetSizes(self.sheet, self.axis, old, self.label)


def _restore_formulas(rewritten: dict) -> list[Command]:
    by_sheet: dict[Sheet, dict[tuple[int, int], str]] = {}
    for (sheet, r, c), raw in rewritten.items():
        by_sheet.setdefault(sheet, {})[(r, c)] = raw
    return [RestoreRaw(sheet, raws) for sheet, raws in by_sheet.items()]


class RestoreRaw(Command):
    """Set raw text of cells, keeping their current style."""

    def __init__(self, sheet: Sheet, raws: dict[tuple[int, int], str]):
        self.sheet, self.raws = sheet, raws

    def apply(self, doc: Document) -> Command:
        old = {}
        for (r, c), raw in self.raws.items():
            old[(r, c)] = self.sheet.raw(r, c)
            doc.workbook.set_cell(self.sheet, r, c, raw, self.sheet.style(r, c))
        return RestoreRaw(self.sheet, old)


def _snapshot(wb: Workbook, label: str, *sheets: Sheet) -> list[Command]:
    """Commands restoring the sheets' current position-bound attributes."""
    return [SetSheetAttr(s, attr, value, label) for s, attr, value in snapshot(wb, *sheets)]


def _line_state(sheet: Sheet, axis: Axis, label: str) -> list[Command]:
    """Commands restoring current hidden, filtered and locked lines."""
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

    def apply(self, doc: Document) -> Command:
        state = _snapshot(doc.workbook, self.label, self.sheet) + _line_state(
            self.sheet, self.axis, self.label
        )
        rewritten, names_old, table_cells = doc.workbook.insert_lines(
            self.sheet, self.axis, self.index, self.count
        )
        # headers / calculated formulas of new table lines; undo clears them first
        filled = [SetCells(self.sheet, table_cells).apply(doc)] if table_cells else []
        return Transaction(
            filled
            + [DeleteLines(self.sheet, self.axis, self.index, self.count, self.label)]
            + _restore_rewrites(rewritten, names_old)
            + state,
            self.label,
        )


class DeleteLines(Command):
    def __init__(self, sheet: Sheet, axis: Axis, index: int, count: int, label: str = ""):
        self.sheet, self.axis, self.index, self.count = sheet, Axis(axis), index, count
        self.label = label or f"Delete {self.axis.plural}"

    def apply(self, doc: Document) -> Command:
        state = _snapshot(doc.workbook, self.label, self.sheet) + _line_state(
            self.sheet, self.axis, self.label
        )
        removed, sizes, rewritten, names_old, freeze = doc.workbook.delete_lines(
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
        commands += _restore_rewrites(rewritten, names_old) + state
        return Transaction(commands, self.label)


def _restore_rewrites(rewritten: dict, names_old: dict) -> list[Command]:
    return _restore_formulas(rewritten) + _restore_names(names_old)


def _restore_names(names_old: dict) -> list[Command]:
    """names_old: {(scope sheet or None, key): old DefinedName}."""
    return [
        SetName(d.name, d.target, scope=scope, hidden=d.hidden, comment=d.comment)
        for (scope, _k), d in names_old.items()
    ]


class SetSheetAttr(Command):
    """Set a sheet attribute (lists, dicts, sets copied). List and dict
    attributes change only differing items (SpliceItems, SetEntries)."""

    def __init__(self, sheet: Sheet, attr: str, value, label: str = ""):
        if isinstance(value, (list, dict, set)):
            value = type(value)(value)
        self.sheet, self.attr, self.value, self.label = sheet, attr, value, label
        self._edit: Command | None = None

    def apply(self, doc: Document) -> Command:
        if self.attr == "hidden" and self.value:
            _check_stays_visible(doc.workbook, self.sheet)
        current = getattr(self.sheet, self.attr)
        if isinstance(current, list) and isinstance(self.value, list):
            self._edit = SpliceItems(
                self.sheet, self.attr, list_splices(current, self.value), self.label
            )
        elif isinstance(current, dict) and isinstance(self.value, dict):
            changed = {
                key: self.value.get(key)
                for key in dict.fromkeys([*current, *self.value])
                if not _same(current.get(key), self.value.get(key))
            }
            self._edit = SetEntries(self.sheet, self.attr, changed, self.label)
        else:
            self._edit = self
            old = doc.workbook.set_sheet_attr(self.sheet, self.attr, self.value)
            return SetSheetAttr(self.sheet, self.attr, old, self.label)
        return self._edit.apply(doc)

    def effect(self) -> Command:
        if self._edit is None:
            raise _not_applied(self)
        return self._edit


def _same(a, b) -> bool:
    return a is b or a == b


def list_splices(old: list, new: list) -> list[tuple[int, int, list]]:
    """Splices (index, removed count, inserted items) turning `old` into
    `new`, last first: indices refer to `old`."""
    start, end_old, end_new = 0, len(old), len(new)
    while start < min(end_old, end_new) and _same(old[start], new[start]):
        start += 1
    while end_old > start and end_new > start and _same(old[end_old - 1], new[end_new - 1]):
        end_old, end_new = end_old - 1, end_new - 1
    a, b = old[start:end_old], new[start:end_new]
    # SequenceMatcher needs hashable items: number them by equality
    seen: list = []

    def key(item) -> int:
        for i, other in enumerate(seen):
            if _same(item, other):
                return i
        seen.append(item)
        return len(seen) - 1

    keys_a, keys_b = [key(x) for x in a], [key(x) for x in b]
    opcodes = SequenceMatcher(None, keys_a, keys_b, autojunk=False).get_opcodes()
    return [
        (start + i1, i2 - i1, b[j1:j2])
        for tag, i1, i2, j1, j2 in reversed(opcodes)
        if tag != "equal"
    ]


class SpliceItems(Command):
    """Splices (index, removed count, inserted items) of list attribute `attr`, in order."""

    def __init__(self, sheet: Sheet, attr: str, splices, label: str = ""):
        self.sheet, self.attr, self.label = sheet, attr, label
        self.splices = [(i, n, list(items)) for i, n, items in splices]

    def apply(self, doc: Document) -> Command:
        if not self.splices:
            return SpliceItems(self.sheet, self.attr, [], self.label)
        items = list(getattr(self.sheet, self.attr))
        undo = []
        for index, removed, inserted in self.splices:
            if not 0 <= index <= index + removed <= len(items):
                raise IndexError(f"splice {index}+{removed} of {len(items)} {self.attr}")
            undo.append((index, len(inserted), items[index : index + removed]))
            items[index : index + removed] = inserted
        doc.workbook.set_sheet_attr(self.sheet, self.attr, items)
        return SpliceItems(self.sheet, self.attr, undo[::-1], self.label)


class SetEntries(Command):
    """Set entries of dict attribute `attr`; None removes."""

    def __init__(self, sheet: Sheet, attr: str, entries: dict, label: str = ""):
        self.sheet, self.attr, self.entries, self.label = sheet, attr, dict(entries), label

    def apply(self, doc: Document) -> Command:
        if not self.entries:
            return SetEntries(self.sheet, self.attr, {}, self.label)
        items = dict(getattr(self.sheet, self.attr))
        old = {}
        for key, value in self.entries.items():
            old[key] = items.get(key)
            if value is None:
                items.pop(key, None)
            else:
                items[key] = value
        doc.workbook.set_sheet_attr(self.sheet, self.attr, items)
        return SetEntries(self.sheet, self.attr, old, self.label)


class SetFreeze(Command):
    """Freeze first `rows` rows and `cols` columns (0 = none)."""

    def __init__(self, sheet: Sheet, rows: int, cols: int, label: str = "Freeze Panes"):
        self.sheet, self.rows, self.cols, self.label = sheet, rows, cols, label

    def apply(self, doc: Document) -> Command:
        old_rows, old_cols = doc.workbook.set_freeze(self.sheet, self.rows, self.cols)
        return SetFreeze(self.sheet, old_rows, old_cols, self.label)


class SetHidden(Command):
    def __init__(self, sheet: Sheet, axis: Axis, hidden, label: str = ""):
        self.sheet, self.axis, self.hidden = sheet, Axis(axis), set(hidden)
        self.label = label or f"Hide {self.axis.plural}"

    def apply(self, doc: Document) -> Command:
        old = doc.workbook.set_hidden_lines(self.sheet, self.axis, self.hidden)
        return SetHidden(self.sheet, self.axis, old, self.label)


class SetLineLocks(Command):
    """Replace cell protection flags of rows/columns (LineSizes.lock/locks)."""

    def __init__(self, sheet: Sheet, axis: Axis, lock, locks: dict, label: str = ""):
        self.sheet, self.axis, self.lock, self.locks = sheet, Axis(axis), lock, dict(locks)
        self.label = label or "Protect Cells"

    def apply(self, doc: Document) -> Command:
        lock, locks = doc.workbook.set_line_locks(self.sheet, self.axis, self.lock, self.locks)
        return SetLineLocks(self.sheet, self.axis, lock, locks, self.label)


class HideSheet(SetSheetAttr):
    def __init__(self, sheet: Sheet, hidden: bool = True, label: str = ""):
        label = label or ("Hide Sheet" if hidden else "Show Sheet")
        super().__init__(sheet, "hidden", hidden, label)


class SetConditional(SetSheetAttr):
    def __init__(self, sheet: Sheet, rules: list, label: str = "Conditional Formatting"):
        super().__init__(sheet, "conditional", rules, label)


class SetValidation(SetSheetAttr):
    def __init__(self, sheet: Sheet, rules: list, label: str = "Data Validation"):
        super().__init__(sheet, "validation", rules, label)


class SetNotes(SetSheetAttr):
    def __init__(self, sheet: Sheet, notes: dict, label: str = "Edit Note"):
        super().__init__(sheet, "notes", notes, label)


class SetAutoFilter(SetSheetAttr):
    """AutoFilter: filter buttons over a range."""

    def __init__(self, sheet: Sheet, autofilter, label: str = "Filter"):
        super().__init__(sheet, "autofilter", autofilter, label)


class SetEditRanges(SetSheetAttr):
    """Ranges editable on a protected sheet (model.protection.EditRange)."""

    def __init__(self, sheet: Sheet, edit_ranges: list, label: str = "Editable Ranges"):
        super().__init__(sheet, "edit_ranges", edit_ranges, label)


class SetScenarios(SetSheetAttr):
    """List of model.scenario.Scenario."""

    def __init__(self, sheet: Sheet, scenarios: list, label: str = "Scenarios"):
        super().__init__(sheet, "scenarios", scenarios, label)


class SetPivots(SetSheetAttr):
    def __init__(self, sheet: Sheet, pivots: list, label: str = "Pivot Table"):
        super().__init__(sheet, "pivots", pivots, label)


class SetSheetProtection(SetSheetAttr):
    """protection: model.protection.SheetProtection, None unprotects."""

    def __init__(self, sheet: Sheet, protection, label: str = ""):
        label = label or ("Protect Sheet" if protection is not None else "Unprotect Sheet")
        super().__init__(sheet, "protection", protection, label)


class SetExternal(Command):
    """Replace linked workbooks."""

    def __init__(self, external: dict, label: str = "Update Links"):
        self.external, self.label = dict(external), label

    def apply(self, doc: Document) -> Command:
        return SetExternal(doc.workbook.set_external(self.external), self.label)


class SetWorkbookProtection(Command):
    """Protect or unprotect the workbook structure."""

    def __init__(self, protection, label: str = ""):
        self.protection = protection
        self.label = label or (
            "Protect Workbook" if protection is not None else "Unprotect Workbook"
        )

    def apply(self, doc: Document) -> Command:
        old = doc.workbook.set_workbook_protection(self.protection)
        return SetWorkbookProtection(old, self.label)


class SetFiltered(Command):
    """Replace the rows hidden by filters."""

    def __init__(self, sheet: Sheet, rows, label: str = "Filter"):
        self.sheet, self.rows, self.label = sheet, set(rows), label

    def apply(self, doc: Document) -> Command:
        old = doc.workbook.set_filtered(self.sheet, self.rows)
        return SetFiltered(self.sheet, old, self.label)


class ReapplyFilters(Command):
    """Hide rows not matching the sheet's filters, by current values
    (recalculated first)."""

    def __init__(self, sheet: Sheet, label: str = "Filter"):
        self.sheet, self.label = sheet, label
        self._rows: set[int] | None = None

    def apply(self, doc: Document) -> Command:
        doc.settle()
        self._rows = filtered_rows(self.sheet)
        old = doc.workbook.set_filtered(self.sheet, self._rows)
        return SetFiltered(self.sheet, old, self.label)

    def effect(self) -> Command:
        # values may differ elsewhere (RAND, NOW)
        if self._rows is None:
            raise _not_applied(self)
        return SetFiltered(self.sheet, self._rows, self.label)


class SetTables(SetSheetAttr):
    def __init__(self, sheet: Sheet, tables: list, label: str = "Table"):
        super().__init__(sheet, "tables", tables, label)


class RenameTable(Command):
    """Renames uses in formulas too."""

    def __init__(self, old: str, new: str, label: str = "Rename Table"):
        self.old, self.new, self.label = old, new, label

    def apply(self, doc: Document) -> Command:
        rewritten = doc.workbook.rename_table(self.old, self.new)
        return UndoRename(self, RenameTable(self.new, self.old, self.label), rewritten)


class RenameTableColumn(Command):
    """Renames uses in formulas too."""

    def __init__(self, table: str, old: str, new: str, label: str = "Rename Column"):
        self.table, self.old, self.new, self.label = table, old, new, label

    def apply(self, doc: Document) -> Command:
        rewritten = doc.workbook.rename_table_column(self.table, self.old, self.new)
        back = RenameTableColumn(self.table, self.new, self.old, self.label)
        return UndoRename(self, back, rewritten)


class UndoRename(Command):
    """Rename back and restore formula text {(sheet, row, col): raw}; inverse: `forward`."""

    def __init__(self, forward: Command, back: Command, rewritten: dict):
        self.forward, self.back, self.rewritten = forward, back, rewritten
        self.label = forward.label

    def apply(self, doc: Document) -> Command:
        self.back.apply(doc)
        for command in _restore_formulas(self.rewritten):
            command.apply(doc)
        return self.forward


class SetDrawings(SetSheetAttr):
    """Objects above the cells (model.drawing)."""

    def __init__(self, sheet: Sheet, drawings: list, label: str = "Edit Pictures"):
        super().__init__(sheet, "drawings", drawings, label)


class SetLinks(SetSheetAttr):
    def __init__(self, sheet: Sheet, links: dict, label: str = "Edit Link"):
        super().__init__(sheet, "links", links, label)


class SetMerges(SetSheetAttr):
    def __init__(self, sheet: Sheet, merges: list, label: str = "Merge Cells"):
        super().__init__(sheet, "merges", merges, label)


class MoveCells(Command):
    """Move a block, rewriting all references to it."""

    def __init__(
        self, src_sheet: Sheet, src, dst_sheet: Sheet, row: int, col: int, label: str = "Move Cells"
    ):
        self.src_sheet, self.src, self.dst_sheet = src_sheet, src, dst_sheet
        self.row, self.col, self.label = row, col, label

    def apply(self, doc: Document) -> Command:
        drow, dcol = self.row - self.src.top, self.col - self.src.left
        state = _snapshot(doc.workbook, self.label, self.src_sheet, self.dst_sheet)
        old_src, old_dst, rewritten, names_old = doc.workbook.move_cells(
            self.src_sheet, self.src, self.dst_sheet, drow, dcol
        )
        # restore both blocks; source last as it may overlap the destination
        return Transaction(
            [SetCells(self.dst_sheet, old_dst), SetCells(self.src_sheet, dict(old_src))]
            + _restore_rewrites(rewritten, names_old)
            + state,
            self.label,
        )


class SetName(Command):
    """Define a name (target AST) or delete it (target None) in workbook or
    sheet `scope`."""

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

    def apply(self, doc: Document) -> Command:
        old = doc.workbook.define_name(
            self.name, self.target, self.scope, self.hidden, self.comment
        )
        if old is None:
            return SetName(self.name, None, self.label, self.scope)
        return SetName(old.name, old.target, self.label, self.scope, old.hidden, old.comment)


class RenameName(Command):
    def __init__(self, old: str, new: str, label: str = "Rename Name", scope: Sheet | None = None):
        self.old, self.new, self.label, self.scope = old, new, label, scope

    def apply(self, doc: Document) -> Command:
        doc.workbook.rename_name(self.old, self.new, self.scope)
        return RenameName(self.new, self.old, self.label, self.scope)


class MoveNameScope(Command):
    """Scope None: workbook. Rewrites the formulas that use it."""

    def __init__(
        self, name: str, old_scope: Sheet | None, new_scope: Sheet | None, label: str = "Edit Name"
    ):
        self.name, self.old_scope, self.new_scope, self.label = name, old_scope, new_scope, label

    def apply(self, doc: Document) -> Command:
        doc.workbook.move_name_scope(self.name, self.old_scope, self.new_scope)
        return MoveNameScope(self.name, self.new_scope, self.old_scope, self.label)


class AddSheet(Command):
    """Insert `sheet` with its contents."""

    def __init__(self, sheet: Sheet, index: int, label: str = "Add Sheet"):
        self.sheet, self.index, self.label = sheet, index, label
        self._added: Sheet | None = None

    def apply(self, doc: Document) -> Command:
        _check_sheet_name(doc.workbook, self.sheet.name, None)
        doc.workbook.insert_sheet(self.sheet, self.index)
        # later commands of the same step may change it
        self._added = self.sheet.copy()
        return RemoveSheet(self.sheet, self.label)

    def effect(self) -> Command:
        if self._added is None:
            raise _not_applied(self)
        return AddSheet(self._added, self.index, self.label)


class RemoveSheet(Command):
    def __init__(self, sheet: Sheet, label: str = "Delete Sheet"):
        self.sheet, self.label = sheet, label

    def apply(self, doc: Document) -> Command:
        _check_stays_visible(doc.workbook, self.sheet)
        rules = _snapshot(doc.workbook, self.label)  # rule formulas on every sheet
        index, rewritten, names_old = doc.workbook.remove_sheet(self.sheet)
        return Transaction(
            [AddSheet(self.sheet, index, self.label)]
            + _restore_rewrites(rewritten, names_old)
            + rules,
            self.label,
        )


class RenameSheet(Command):
    def __init__(self, sheet: Sheet, name: str, label: str = "Rename Sheet"):
        self.sheet, self.name, self.label = sheet, name, label

    def apply(self, doc: Document) -> Command:
        _check_sheet_name(doc.workbook, self.name, self.sheet)
        old = doc.workbook.rename_sheet(self.sheet, self.name)
        return RenameSheet(self.sheet, old, self.label)


class MoveSheet(Command):
    def __init__(self, sheet: Sheet, index: int, label: str = "Move Sheet"):
        self.sheet, self.index, self.label = sheet, index, label

    def apply(self, doc: Document) -> Command:
        old = doc.workbook.move_sheet(self.sheet, self.index)
        return MoveSheet(self.sheet, old, self.label)


def _check_sheet_name(wb: Workbook, name: str, sheet: Sheet | None) -> None:
    if problem := wb.sheet_name_problem(name, sheet):
        raise ValueError(problem)


def _check_stays_visible(wb: Workbook, sheet: Sheet) -> None:
    if not any(s is not sheet and not s.hidden for s in wb.sheets):
        raise ValueError(f"{sheet.name!r} is the last visible sheet")


MAX_UNDO = 500  # older steps dropped (may hold large data)


class UndoStack(GObject.Object):
    """Stacks of (id, label, inverse command); ids identify document states.

    Emits "changed" on every change of the stacks or saved state; read-only
    properties can-undo, can-redo, modified notify on change (bindable)."""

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
        self._latest = 0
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
        self._latest = next(self._ids)
        self._undo.append((self._latest, label, inverse))
        self._redo.clear()
        if len(self._undo) > MAX_UNDO:
            # undoing the rest now ends in the dropped step's state
            self._base = self._undo.pop(0)[0]
        self._notify()

    def undo(self, doc: Document) -> Command | None:
        """Returns applied command, or None. Failed steps are dropped with an error."""
        if not self._undo:
            return None
        sid, label, inverse = self._undo.pop()
        try:
            self._redo.append((sid, label, inverse.apply(doc)))
        finally:
            self._latest = sid
            self._notify()
        return inverse

    def redo(self, doc: Document) -> Command | None:
        """Command applied, or None."""
        if not self._redo:
            return None
        sid, label, command = self._redo.pop()
        try:
            self._undo.append((sid, label, command.apply(doc)))
        finally:
            self._latest = sid
            self._notify()
        return command

    def latest(self) -> tuple[int, Command] | None:
        """Id and command of the entry last pushed, undone or redone."""
        for sid, _label, command in (*self._undo[-1:], *self._redo[-1:]):
            if sid == self._latest:
                return sid, command
        return None

    def replace(self, sid: int, command: Command) -> None:
        """Set entry `sid`'s command, if still kept."""
        for stack in (self._undo, self._redo):
            for i, (s, label, _old) in enumerate(stack):
                if s == sid:
                    stack[i] = (sid, label, command)
                    return

    def _notify(self) -> None:
        now = (self.can_undo, self.can_redo, self.modified)
        for name, old, new in zip(("can-undo", "can-redo", "modified"), self._shown, now):
            if old != new:
                self.notify(name)
        self._shown = now
        self.emit("changed")
