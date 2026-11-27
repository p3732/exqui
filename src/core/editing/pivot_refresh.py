# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Automatic pivot table refresh, at most once per MIN_INTERVAL seconds.

A source data (or structure) change refreshes at once if the last refresh is
MIN_INTERVAL ago, else one refresh is scheduled for then; idle while nothing
changes. Definition changes refresh immediately (refresh_now).
"""

import time
from collections.abc import Callable

from ..features import pivots
from ..util.mainloop import SourceId
from . import book_ops
from .document import ChangeSet, Document

MIN_INTERVAL = 5.0  # seconds between automatic refreshes


class PivotRefresher:
    def __init__(self, on_problems: Callable[[list[str]], None]):
        self.document: Document | None = None
        self._on_problems = on_problems
        self._last = -MIN_INTERVAL  # monotonic time of the last refresh
        self._source = SourceId()  # pending refresh
        self._refreshing = False

    def set_document(self, document: Document | None) -> None:
        self.stop()
        self.document = document
        if document is not None and self._pivots():
            self.refresh_now()  # loaded files: Exqui's layout from the start

    def stop(self) -> None:
        self._source.remove()

    def _pivots(self) -> list:
        doc = self.document
        return [p for s in doc.workbook.sheets for p in s.pivots] if doc is not None else []

    def changed(self, cs: ChangeSet) -> None:
        """Schedule a refresh if source data changed."""
        if self._refreshing or self._source.added:
            return
        found = self._pivots()
        if not found:
            return
        if not cs.structure and not any(pivots.uses_cells(p, cs.cells) for p in found):
            return
        wait = self._last + MIN_INTERVAL - time.monotonic()
        if wait <= 0:
            self._source.add_idle(self._run)
        else:
            self._source.add_timeout(int(wait * 1000) + 1, self._run)

    def refresh_now(self) -> None:
        self.stop()
        self._run()

    def _run(self) -> None:
        if self.document is None:
            return
        self._last = time.monotonic()
        self._refreshing = True  # own cell changes must not reschedule
        try:
            problems = book_ops.refresh_pivots(self.document)
        finally:
            self._refreshing = False
        if problems:
            self._on_problems(problems)
