# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Commands applied at once but only added to the undo history when confirmed,
e.g. one undo step for stepping through font sizes."""

import weakref
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..util.mainloop import SourceId

if TYPE_CHECKING:
    from ..model.sheet import Sheet
    from .commands import Command
    from .document import Document

PREVIEW_TIMEOUT = 1000  # ms after the last of several steps


@dataclass(frozen=True, slots=True)
class _Step:
    key: object
    command: Command
    inverse: Command
    touched: frozenset | None  # changed cells; None: any, as it moved cells


class Preview:
    """Every other change of the document that `touches` its cells has to `confirm` first."""

    def __init__(self, document: Document):
        # weak: closed workbooks are freed without waiting for garbage collection
        self._document = weakref.ref(document)
        self._step: _Step | None = None
        self._timer = SourceId()
        self.count = 0  # updates of the running preview, including the one being built

    def show(
        self, build: Callable[[], Command | None], key, timeout: int | None = None
    ) -> Command | None:
        """Apply the command from `build` as a preview.

        With the same `key` as the running preview it replaces that preview, and `build` sees
        the state before it. Formula results are only up to date there after `Document.settle`.
        The preview is auto-confirmed after `timeout` ms, which restarts with each update."""
        doc = self._document()
        if self._step is None or self._step.key != key:
            self.confirm()
            self.count = 0
        self.count += 1
        changed = self._take_back(doc)
        try:
            command = build()
            if command is not None:
                changed = True
                inverse, changes = command.apply(doc), doc.workbook.changes
                touched = None if changes.rebuild else frozenset(changes.touched)
                self._step = _Step(key, command, inverse, touched)
        finally:
            doc.history.set_previewing(self._step is not None)
            if changed:
                doc.flush()
        if self._step is not None and timeout is not None:
            self._timer.add_timeout(timeout, self.confirm)
        return command

    def confirm(self) -> None:
        """Make the running preview, if any, an undo step."""
        self._timer.remove()
        step, self._step = self._step, None
        doc = self._document()
        if step is not None and doc is not None:
            doc.history.push(step.command.label, step.inverse)
            doc.emit("applied", step.command)

    def touches(self, sheet: Sheet, cells: Iterable[tuple[int, int]]) -> bool:
        """Whether the running preview, if any, may have changed one of the cells."""
        if self._step is None:
            return False
        touched = self._step.touched
        return touched is None or any((sheet, r, c) in touched for r, c in cells)

    def discard(self) -> None:
        """Take back the running preview, if any."""
        doc = self._document()
        if self._take_back(doc):
            doc.history.set_previewing(False)
            doc.flush()

    def _take_back(self, doc: Document) -> bool:
        self._timer.remove()
        step, self._step = self._step, None
        if step is None:
            return False
        step.inverse.apply(doc)
        return True
