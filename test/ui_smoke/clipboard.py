"""Smoke steps. Copy, cut and paste."""

from exqui.core.model.address import Range
from gi.repository import Gdk

from .util import (
    check,
    check_eq,
    frames,
    key,
    put,
    shot,
    undo,
    undo_mark,
    undo_to,
    until,
)


def paste_extras(ctx):
    """Copy + paste carries notes; pasted invalid values are reported and circled;
    copied charts are offered as images."""
    win, wb, grid, sheet = ctx.win, ctx.wb, ctx.grid, ctx.sheet
    from exqui.core.editing.commands import SetNotes, SetValidation
    from exqui.core.features.notes import Note
    from exqui.core.features.validation import Rule
    from exqui.ui.dialog.chart_dialog import ChartDialog

    history_mark = undo_mark(win)
    messages = []
    handler = grid.connect("message", lambda _g, text: messages.append(text))
    grid.set_cell_text(0, 30, "50")
    wb.execute(SetNotes(sheet, {**sheet.notes, (0, 30): Note("too much")}))
    wb.execute(
        SetValidation(
            sheet,
            [*sheet.validation, Rule((Range.parse("AF1:AF5"),), "whole", "between", ("1", "10"))],
        )
    )
    grid.select_range(Range.parse("AE1"))
    win.activate_action("win.copy", None)
    grid.select_range(Range.parse("AE4"))
    win.activate_action("win.paste", None)
    yield
    check_eq(sheet.notes.get((3, 30)), Note("too much"), "copy + paste carries the note")
    # text from another app keeps the cells' validation: 50 breaks "whole number 1–10"
    grid.get_clipboard().set("50\n7")
    grid.select_range(Range.parse("AF2"))
    win.activate_action("win.paste", None)
    yield from until(lambda: sheet.value(2, 31) == 7, 10)
    check(
        sheet.value(1, 31) == 50
        and ngettext(
            "{count} pasted value does not meet the data validation – "
            "Circle Invalid Data in the main menu marks it",
            "{count} pasted values do not meet the data validation – "
            "Circle Invalid Data in the main menu marks them",
            1,
        ).format(count=1)
        in messages,
        f"pasted invalid values are reported ({messages[-1:] if messages else messages})",
    )
    check_eq(grid.invalid_cells(), {(1, 31)}, "the invalid cell is found")
    win.activate_action("win.circle-invalid", None)
    check(grid.circle_invalid, "Circle Invalid Data switched on")
    grid.select_range(Range.parse("AD1"))
    yield
    yield from shot(win, "32-circle-invalid")
    win.activate_action("win.circle-invalid", None)
    grid.disconnect(handler)
    undo_to(win, history_mark)
    check(sheet.cell(0, 30) is None and (0, 30) not in sheet.notes, "paste checks undone")
    # copying a chart offers it to other apps as an image
    grid.select_range(Range.parse("B1:C4"))
    win.activate_action("win.insert-chart", None)
    yield
    dialog = win.get_visible_dialog()
    if isinstance(dialog, ChartDialog):
        dialog.on_apply()
    yield
    win.activate_action("win.copy", None)
    formats = grid.get_clipboard().get_formats()
    check(
        formats.contain_gtype(Gdk.Texture) and formats.contain_mime_type("image/png"),
        f"a copied chart is offered as an image ({formats.to_string()})",
    )
    undo(win)
    grid.select_drawing(None)
    check(not sheet.drawings, "chart for copying removed")


def internal_round_trip(ctx):
    """Clipboard: internal round trip."""
    grid, sheet = ctx.grid, ctx.sheet
    grid.select_range(Range.parse("A1:B3"))
    grid.copy()
    grid.selection.set(9, 0)
    grid.paste()
    yield from frames(2)
    check(sheet.raw(10, 0) == "Apple" and sheet.raw(9, 1) == "Price", "paste via clipboard")


def cut_paste(ctx):
    """Cut & paste moves cells."""
    win, wb, grid, sheet = ctx.win, ctx.wb, ctx.grid, ctx.sheet
    put(wb, sheet, {"F1": "1", "F2": "2"})
    grid.select_range(Range.parse("F1:F2"))
    win.activate_action("win.cut", None)
    grid.selection.set(0, 8)
    grid.paste()
    yield from frames(2)
    check(sheet.raw(0, 5) == "" and sheet.value(0, 8) == 1, "cut + paste moves cells")
    undo(win)
    check(sheet.value(0, 5) == 1 and sheet.raw(0, 8) == "", "undo cut-paste")


def move_block(ctx):
    """Cut + paste moves a block: formulas and names follow; the cut marquee."""
    win, wb, grid, sheet = ctx.win, ctx.wb, ctx.grid, ctx.sheet
    from exqui.core.editing.commands import SetName
    from exqui.core.features.names import target_for_range

    wb.execute(SetName("Qty", target_for_range(sheet.name, Range.parse("$C$2:$C$4"))))
    grid.select_range(Range.parse("B2:C4"))
    win.activate_action("win.cut", None)
    grid.select_range(Range.parse("J10"))
    grid.paste()
    yield from frames(2)
    check(sheet.raw(1, 1) == "" and sheet.value(9, 9) == 1.5, "cut + paste moved the block")
    check_eq(sheet.raw(1, 3), "=J10*K10", "formula follows moved cells")
    check_eq(sheet.value(4, 3), 30, "dependent SUM unchanged in value")
    check_eq(wb.names["qty"].ref_text(), f"{sheet.name}!$K$10:$K$12", "name follows moved cells")
    undo(win)
    check(sheet.raw(1, 3) == "=B2*C2" and sheet.value(1, 1) == 1.5, "undo move")
    grid.select_range(Range.parse("B2:C4"))
    win.activate_action("win.cut", None)
    yield
    yield from shot(win, "07b-cut-marquee")
    grid.select_range(Range.parse("C3:E5"))  # partly overlapping the cut range
    yield
    yield from shot(win, "07c-cut-partly-selected")
    key(grid, Gdk.KEY_Escape)
    from exqui.ui.grid.render import _subtract

    pieces = _subtract(Range.parse("B2:C4"), Range.parse("C3:E5"))
    check(
        sorted(p.to_a1() for p in pieces) == ["B2:C2", "B3:B4"], f"cut minus selection ({pieces})"
    )
