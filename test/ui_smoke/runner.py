# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Runs the steps one frame at a time, each in a fresh window (any order works).

Environment variables:
- EXQUI_SMOKE_ONLY=data.tables,toolbar picks steps (`area.step`) or areas
- EXQUI_SMOKE_SHUFFLE=<seed> shuffles them
- EXQUI_SMOKE_SHARD=<i>/<n> runs only the i-th (from 0) of n parts; set by
  build-aux/run-ui-smoke.sh for EXQUI_SMOKE_JOBS parallel processes
- EXQUI_SMOKE_TIMES=<file> step times of earlier runs ("<seconds> <area.step>" lines), to make
  these parts take equally long; must be the same for all parts of a run
- EXQUI_SMOKE_TIMES_OUT=<file> gets the step times of this run
- EXQUI_SMOKE_LANG sets the locale (default de_DE.UTF-8; via build-aux/run-ui-smoke.sh)
- EXQUI_SMOKE_STEP_MS=<ms> fixed pause per step instead of waiting for the next painted
  frame (tells timing problems from real failures)
"""

import inspect
import os
import random
import sys
import time
import traceback

from exqui.app import ExquiApplication
from gi.repository import Gdk, Gio, GLib

from . import (
    annotations,
    clipboard,
    data,
    drawings,
    editing,
    files,
    formatting,
    formulas,
    grid,
    protection,
    search,
    structure,
    toolbar,
    util,
    window,
)
from .context import configure, fresh

# order does not matter (fresh window per step; EXQUI_SMOKE_SHUFFLE checks that)
STEPS = [
    window.mixin_contracts,
    editing.typing,
    formatting.number_formats,
    editing.selection_indicator,
    editing.selection_menu,
    formulas.spill,
    formulas.external_links,
    formulas.network_links,
    drawings.pictures,
    drawings.charts,
    drawings.chart_sheets,
    drawings.chart_settings_stay,
    clipboard.paste_extras,
    formatting.table_styles_and_notes,
    editing.formula_bar_locale,
    editing.committing,
    structure.insert_rows,
    structure.sheets,
    structure.scrolled_tabs,
    clipboard.internal_round_trip,
    files.save_reload,
    files.file_changed,
    files.external_change,
    files.remote,
    data.scenarios,
    data.scenario_sidebar,
    data.pivot_tables,
    data.pivot_sidebar,
    grid.scrolling,
    grid.text_overflow,
    grid.mouse,
    clipboard.cut_paste,
    grid.ctrl_arrows,
    grid.excel_shortcuts,
    grid.selection_size,
    grid.multi_selection,
    grid.header_context_menu,
    grid.context_menu,
    grid.context_menu_entries,
    structure.close_sheet_tab,
    formatting.toolbar_styles,
    files.pdf_export,
    formulas.named_ranges,
    clipboard.move_block,
    structure.frozen_panes,
    structure.merged_cells,
    formatting.borders,
    toolbar.layout,
    structure.hidden,
    formatting.conditional_formatting,
    formatting.conditional_sidebar,
    data.data_validation,
    data.tables,
    data.sort_and_filter,
    data.filters_of_several_columns,
    data.filter_popover_layout,
    annotations.links,
    annotations.notes,
    search.find_and_replace,
    search.search_field_teardown,
    protection.cells_sheet_workbook,
    files.xlsx,
    files.calculating,
    files.cancel_calculation,
    files.ods,
    files.csv_save,
    files.csv_import,
    window.about_and_shortcuts,
    window.preferences,
    window.closed_dialogs_freed,
    window.closed_window_freed,
    window.sidebar_menu,
    window.used_sidebars_freed,
    window.removed_pages_freed,
    window.printer_freed,
    window.other_dialogs_freed,
    toolbar.focus,
    toolbar.menu_focus,
    toolbar.redo_button,
    toolbar.collapsible_sections,
    toolbar.font_menu,
    toolbar.font_size_steps,
    toolbar.numbers_menu,
    toolbar.cells_menu,
    toolbar.data_menu,
    toolbar.rules_menu,
    toolbar.conditional_button,
    toolbar.table_button,
    toolbar.insert_menu,
    toolbar.collapsed_at_start,
    grid.fill_counts_up,
    window.pane_focus,
    window.toasts_replace,
    window.toast_undo,
    window.outdated_toasts,
    window.preview_dropped,
    window.zoom,
    window.dark_mode,
    window.narrow_window,
]

# 0: next step after the next painted frame, once idle
STEP_MS = int(os.environ.get("EXQUI_SMOKE_STEP_MS", "0"))


def step_name(step):
    return f"{step.__module__.rsplit('.', 1)[-1]}.{step.__name__}"


def earlier_times():
    """{step name: seconds} from EXQUI_SMOKE_TIMES; empty without such a file."""
    try:
        with open(os.environ.get("EXQUI_SMOKE_TIMES", ""), encoding="utf-8") as file:
            return {name: float(seconds) for seconds, name in map(str.split, file)}
    except OSError, ValueError:
        return {}


def split_steps(chosen, count, times):
    """`count` lists with all `chosen` steps, taking about equally long: longest step first,
    each to the list with the least to do. Steps not in `times` count as average ones, so
    without any times every list gets every count-th step."""
    average = sum(times.values()) / len(times) if times else 1
    seconds = {step: times.get(step_name(step), average) for step in chosen}
    parts = [[] for _part in range(count)]
    totals = [0] * count
    for step in sorted(chosen, key=seconds.get, reverse=True):
        shortest = totals.index(min(totals))
        parts[shortest].append(step)
        totals[shortest] += seconds[step]
    return [sorted(part, key=chosen.index) for part in parts]


def selected_steps():
    """STEPS narrowed by EXQUI_SMOKE_ONLY, shuffled by EXQUI_SMOKE_SHUFFLE, of the shard
    EXQUI_SMOKE_SHARD."""
    chosen = list(STEPS)
    only = [s for n in os.environ.get("EXQUI_SMOKE_ONLY", "").split(",") if (s := n.strip())]
    if only:
        chosen = [s for s in STEPS if step_name(s) in only or step_name(s).split(".", 1)[0] in only]
        unknown = [
            n
            for n in only
            if not any(n in (step_name(s), step_name(s).split(".", 1)[0]) for s in STEPS)
        ]
        if unknown:
            raise SystemExit(f"EXQUI_SMOKE_ONLY: unknown steps {unknown}")
    seed = os.environ.get("EXQUI_SMOKE_SHUFFLE")
    if seed:
        random.Random(seed).shuffle(chosen)
        print(f"     order shuffled with seed {seed}")
    shard = os.environ.get("EXQUI_SMOKE_SHARD")
    if shard:
        index, count = map(int, shard.split("/"))
        # shuffled steps also get other steps in their process: no fixed split by times
        chosen = split_steps(chosen, count, {} if seed else earlier_times())[index]
    return chosen


def counted(gen, tally):
    """`gen` (yield from), counting its yields (frames) in tally[0]."""
    while True:
        try:
            next(gen)
        except StopIteration as stop:
            return stop.value
        tally[0] += 1
        yield


def steps(app, outdir, times):
    """Selected steps (yield from), each in a fresh window; yields wait for a painted frame.

    Appends (seconds, frames, name) per step, including its fresh window, to `times`.
    """
    configure()
    for step in selected_steps():
        start, tally = time.monotonic(), [0]
        ctx = yield from counted(fresh(app, outdir), tally)
        print(f"---- {step_name(step)}")
        try:
            if inspect.isgeneratorfunction(step):
                yield from counted(step(ctx), tally)
            else:
                step(ctx)
        except Exception:  # other steps still run
            traceback.print_exc()
            util.check(False, f"{step_name(step)} raised an exception")
        times.append((time.monotonic() - start, tally[0], step_name(step)))


def print_times(times, slowest=10):
    """Slowest steps and total runtime."""
    total = sum(t for t, _, _ in times)
    print(f"\n{len(times)} steps in {total:.1f} s; slowest:")
    for seconds, n, name in sorted(times, reverse=True)[:slowest]:
        print(f"{seconds:6.2f} s {n:5d} frames  {name}")


def save_times(times):
    """Write EXQUI_SMOKE_TIMES_OUT."""
    path = os.environ.get("EXQUI_SMOKE_TIMES_OUT")
    if path:
        with open(path, "w", encoding="utf-8") as file:
            file.writelines(f"{seconds:.2f} {name}\n" for seconds, _, name in times)


def on_activate(app, outdir, times):
    gen = steps(app, outdir, times)

    def advance():
        try:
            next(gen)
        except StopIteration:
            app.quit()
            return GLib.SOURCE_REMOVE
        except Exception:  # any error ends the run as a failure
            traceback.print_exc()
            util.failures.append("exception")
            app.quit()
            return GLib.SOURCE_REMOVE
        schedule()
        return GLib.SOURCE_REMOVE

    def schedule():
        win = app.get_active_window()
        clock = win.get_frame_clock() if win is not None and not STEP_MS else None
        if clock is None:
            GLib.timeout_add(STEP_MS or 50, advance)
            return
        handler = None

        def painted(*_args):
            clock.disconnect(handler)
            # below GTK's resize and redraw priorities
            GLib.idle_add(advance, priority=GLib.PRIORITY_LOW)

        handler = clock.connect("after-paint", painted)
        clock.request_phase(Gdk.FrameClockPhase.PAINT)

    GLib.timeout_add(300, advance)


def run(outdir):
    """Run all steps; returns the exit status (1 if a check failed)."""
    util.OUTDIR = outdir
    sys.excepthook = util.record_exception
    app = ExquiApplication("smoke")
    app.set_flags(app.get_flags() | Gio.ApplicationFlags.NON_UNIQUE)
    times = []
    app.connect("activate", on_activate, outdir, times)
    app.run([sys.argv[0]])
    print_times(times)
    save_times(times)
    print(f"\n{len(util.failures)} failure(s)")
    return 1 if util.failures else 0
