# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Automatic pivot refresh: at once, rate-limited, idle without changes, stopped with the
workbook. Runs the GLib main loop, no display needed."""

import time

from exqui.core.base.address import Range, parse_cell
from exqui.core.editing import pivot_refresh
from exqui.core.editing.commands import SetCells, SetPivots
from exqui.core.editing.pivot_refresh import PivotRefresher
from exqui.core.features import pivots
from exqui.core.model.pivot_table import PivotTable
from exqui.core.model.sheet import DEFAULT_STYLE
from gi.repository import GLib
from helpers import make

DATA = {
    "A1": "Region", "B1": "Sales",
    "A2": "North", "B2": "10",
    "A3": "South", "B3": "20",
}  # fmt: skip


def setup(monkeypatch, interval=0.05):
    """Pivot of A1:B3 at D1 (rows: Region, sum of Sales), followed by a refresher."""
    monkeypatch.setattr(pivot_refresh, "MIN_INTERVAL", interval)
    wb, sheet = make(DATA)
    source = pivots.make_source("Sheet1", Range.parse("A1:B3"))
    pivot = PivotTable("P", source, (0, 3), rows=("Region",), values=(("Sales", "sum"),))
    wb.execute(SetPivots(sheet, [pivot]))
    problems = []
    refresher = PivotRefresher(problems.extend)
    refresher.set_document(wb)  # refreshes at once: the pivot exists
    wb.connect("changed", lambda _wb, cs: refresher.changed(cs))
    return wb, sheet, refresher, problems


def north(sheet):
    return sheet.value(1, 4)  # E2: North's sum


def put(wb, sheet, name, raw):
    wb.execute(SetCells(sheet, {parse_cell(name): (raw, DEFAULT_STYLE)}))


def run_loop(until, seconds=2.0):
    """Iterate the default main context until `until()` or timeout."""
    context, end = GLib.MainContext.default(), time.monotonic() + seconds
    while not until() and time.monotonic() < end:
        context.iteration(False)
        time.sleep(0.005)


def test_refreshes_when_set_and_after_source_changes(monkeypatch):
    wb, sheet, refresher, problems = setup(monkeypatch, interval=0.0)
    assert north(sheet) == 10
    put(wb, sheet, "B2", "100")
    assert refresher._source.added and north(sheet) == 10  # scheduled, not yet run
    run_loop(lambda: north(sheet) == 100)
    assert north(sheet) == 100 and not refresher._source.added and problems == []


def test_waits_for_the_minimum_interval(monkeypatch):
    wb, sheet, _refresher, _problems = setup(monkeypatch, interval=0.3)
    put(wb, sheet, "B2", "100")  # right after the initial refresh
    started = time.monotonic()
    run_loop(lambda: north(sheet) == 100)
    assert north(sheet) == 100 and time.monotonic() - started >= 0.2


def test_other_changes_schedule_nothing(monkeypatch):
    wb, sheet, refresher, _problems = setup(monkeypatch, interval=0.0)
    put(wb, sheet, "H9", "x")  # outside the source
    assert not refresher._source.added


def test_stop_and_set_document_cancel_a_pending_refresh(monkeypatch):
    wb, sheet, refresher, _problems = setup(monkeypatch, interval=0.0)
    put(wb, sheet, "B2", "100")
    refresher.stop()
    run_loop(lambda: False, seconds=0.1)
    assert north(sheet) == 10 and not refresher._source.added
    put(wb, sheet, "B3", "30")
    refresher.set_document(None)
    assert not refresher._source.added
