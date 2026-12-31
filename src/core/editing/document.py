# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Workbook being edited: recalculation, undo and change notification.

The model only notes what its mutators changed; the document registers changed
formulas with the engine, recalculates and emits "changed".
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from gi.repository import GObject

from ..evaluation.engine import CalcEngine, Key
from ..model.workbook import Workbook
from ..registry.position_binding import BINDINGS
from .commands import Command, UndoStack
from .preview import Preview


@dataclass(slots=True)
class ChangeSet:
    cells: set[Key] = field(default_factory=set)
    # sheets, names, row/col sizes, positions or other layout changed
    structure: bool = False


class Document(GObject.Object):
    """Emits "changed" (ChangeSet) after each flush, "applied" (Command) after
    execute, undo, redo and confirming a preview, "preview-dropped" if a change
    by another user conflicts with the preview."""

    __gtype_name__ = "ExquiDocument"
    __gsignals__ = {
        "changed": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "applied": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "preview-dropped": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, workbook: Workbook | None = None, check: Callable[[], None] | None = None):
        """Calculates `workbook` (new one if None); undo history starts empty. `check` is called
        before each formula and can raise to give up."""
        super().__init__()
        self.workbook = Workbook.new() if workbook is None else workbook
        self.workbook.bindings = BINDINGS
        self.workbook.changes.rebuild = True
        self.calc = CalcEngine(self.workbook)
        self.history = UndoStack()
        self.preview = Preview(self)
        self.calc.check = check
        self.flush()
        self.calc.check = None

    # ---------------------------------------------------- commands

    def execute(self, command: Command) -> None:
        self.preview.confirm()
        inverse = command.apply(self)
        self.history.push(command.label, inverse)
        self.flush()
        self.emit("applied", command)

    def apply_remote(self, command: Command) -> None:
        """Apply another copy's change: not undoable, no "applied"; undo history
        not adjusted."""
        with self.preview.suspended():
            command.apply(self)

    def undo(self) -> bool:
        self.preview.confirm()
        return self._applied(self.history.undo(self))

    def redo(self) -> bool:
        self.preview.confirm()
        return self._applied(self.history.redo(self))

    def _applied(self, command: Command | None) -> bool:
        if command is None:
            return False
        self.flush()
        self.emit("applied", command)
        return True

    # --------------------------------------------- recalc & notify

    def settle(self) -> None:
        """Recalculate before flush so commands see current values."""
        changes = self.workbook.changes
        changed = self._recalculate()
        if changes.rebuild:
            changes.rebuild = False
            changes.layout = True
        changes.touched |= changed | changes.pending
        changes.pending = set()

    def flush(self) -> ChangeSet:
        """Recalculate pending changes and emit "changed"."""
        changes = self.workbook.changes
        changed = self._recalculate()
        cs = ChangeSet(
            changed | changes.touched | changes.pending, changes.rebuild or changes.layout
        )
        changes.pending = set()
        changes.touched = set()
        changes.layout = changes.rebuild = False
        self.emit("changed", cs)
        return cs

    def _recalculate(self) -> set:
        """Register changed formulas, recalculate pending and volatile cells
        (all after a rebuild); returns changed cells."""
        changes, calc = self.workbook.changes, self.calc
        if changes.rebuild:
            changes.formulas.clear()
            changes.names.clear()
            changes.hidden_rows.clear()
            return calc.recalculate(calc.rebuild())
        users = set()
        for name in changes.names:
            users |= calc.name_users(name)
        for key in changes.formulas | users:
            sheet, r, c = key
            cell = sheet.cells.get((r, c))
            if cell is None:
                calc.unregister(key)
            else:
                calc.register(key, cell.formula)
                if key in users:
                    changes.pending.add(key)
        changes.formulas.clear()
        changes.names.clear()
        for sheet in changes.hidden_rows:
            changes.pending |= calc.hidden_row_users(sheet)
        changes.hidden_rows.clear()
        if changes.pending or calc.volatile:
            return calc.recalculate(changes.pending)
        return set()
