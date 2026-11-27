"""Automatic pivot table refresh, at most once per MIN_INTERVAL seconds.

A change of a pivot's source data (or of the sheet structure) refreshes at
once if the last refresh is MIN_INTERVAL ago, else one refresh is scheduled
for when it is; nothing runs while nothing changes. Definition changes made in
the pivot dialog refresh immediately (refresh_now).
"""

import time
from typing import Callable

from ..editing import book_ops
from ..model.workbook import ChangeSet, Workbook
from ..source import SourceId
from . import pivots

MIN_INTERVAL = 5.0  # seconds between automatic refreshes


class PivotRefresher:
    def __init__(self, on_problems: Callable[[list[str]], None]):
        self.workbook: Workbook | None = None
        self._on_problems = on_problems
        self._last = -MIN_INTERVAL  # monotonic time of the last refresh
        self._source = SourceId()  # pending refresh
        self._refreshing = False

    def set_workbook(self, workbook: Workbook | None) -> None:
        self.stop()
        self.workbook = workbook
        if workbook is not None and self._pivots():
            self.refresh_now()  # files: Exqui's layout from the start

    def stop(self) -> None:
        self._source.remove()

    def _pivots(self) -> list:
        wb = self.workbook
        return [p for s in wb.sheets for p in s.pivots] if wb is not None else []

    def changed(self, cs: ChangeSet) -> None:
        """Workbook listener: schedule a refresh if source data changed."""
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
        if self.workbook is None:
            return
        self._last = time.monotonic()
        self._refreshing = True  # its own cell changes do not schedule another
        try:
            problems = book_ops.refresh_pivots(self.workbook)
        finally:
            self._refreshing = False
        if problems:
            self._on_problems(problems)
