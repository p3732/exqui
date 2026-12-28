# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Smoke steps: hyperlinks and notes."""

from exqui.core.base.address import Range
from gi.repository import Gdk, Gtk

from .util import (
    FakeGesture,
    center,
    check,
    check_eq,
    context_labels,
    find_buttons_in,
    frames,
    iter_controllers,
    key,
    shot,
    undo,
)


def links(ctx):
    """Dialog, hit testing, opening, internal links."""
    win, launched = ctx.win, ctx.launched
    grid, sheet = ctx.current()
    from exqui.ui.dialog.link_dialog import LinkDialog

    grid.select_range(Range.parse("J2"))
    grid._rebuild_context_menu()
    labels = context_labels(grid)
    check(
        _("Add _Link…") in labels and _("Open Li_nk") not in labels,
        f"context menu offers Add Link ({labels})",
    )
    check(
        "<Control>k"
        in [
            s.get_trigger().to_string()
            for c in iter_controllers(grid)
            if isinstance(c, Gtk.ShortcutController)
            for s in (c.get_item(i) for i in range(c.get_n_items()))
        ],
        "Ctrl+K adds a link",
    )
    win.activate_action("win.edit-link", None)
    yield
    dialog = win.get_visible_dialog()
    check(
        isinstance(dialog, LinkDialog) and dialog.get_title() == _("Add Link"), "link dialog opens"
    )
    if dialog is not None:
        dialog.address_row.set_text("Nowhere!A1")
        check(
            not dialog.apply_button.get_sensitive() and dialog.address_row.has_css_class("error"),
            "link to a missing sheet is rejected",
        )
        dialog.address_row.set_text("www.gnome.org")
        check(
            dialog.apply_button.get_sensitive()
            and "https://www.gnome.org" in dialog.group.get_description(),
            f"address completed ({dialog.group.get_description()!r})",
        )
        dialog.text_row.set_text("GNOME website")
        yield
        yield from shot(dialog, "20-link-dialog")
        dialog.on_apply()
    yield
    link = sheet.links.get((1, 9))
    check(
        link is not None
        and link.target == "https://www.gnome.org"
        and sheet.raw(1, 9) == "GNOME website"
        and sheet.style(1, 9).underline,
        f"link added ({link})",
    )
    # second, internal link below
    grid.select_range(Range.parse("J3"))
    win.activate_action("win.edit-link", None)
    yield
    dialog = win.get_visible_dialog()
    if dialog is not None:
        dialog.address_row.set_text("A1")
        dialog.on_apply()
    yield
    check(
        sheet.links.get((2, 9)) is not None
        and sheet.links[(2, 9)].target == "#A1"
        and sheet.raw(2, 9) == "A1",
        "internal link added",
    )
    grid.select_range(Range.parse("A1"))
    yield
    # only the text opens the link, not the rest of the cell
    grid.scroll_to(2, 11)  # J and K in view
    yield from frames(2)
    yield from shot(win, "20b-links")
    jx, jy, _jw, jh = grid.cell_rect(1, 9)
    text_point = (jx + 6, jy + jh / 2)  # text starts at the padding
    check(grid.link_at_point(*text_point) is not None, "link text is hit")
    sx, sy, sw, sh = grid.cell_rect(2, 9)  # J3: short text "A1"
    check(
        grid.link_at_point(sx + 6, sy + sh / 2) is not None
        and grid.link_at_point(sx + sw - 4, sy + sh / 2) is None,
        "the empty part of a link cell is no link",
    )
    kx, ky, _kw, kh = grid.cell_rect(1, 10)  # "GNOME website" overflows into K2
    check(grid.link_at_point(kx + 4, ky + kh / 2) is not None, "overflowing link text is hit")
    opened = []
    handler = grid.connect("link-activated", lambda _g, t: opened.append(t))
    grid._on_pressed(FakeGesture(*text_point), 1, *text_point)
    check(
        opened == ["https://www.gnome.org"]
        and grid.selection.active == (1, 9)
        and launched == ["https://www.gnome.org"],
        f"click on the link text opens it ({opened}, {launched})",
    )
    grid.disconnect(handler)
    # internal link jumps to the cell
    ix, iy, _iw, ih = grid.cell_rect(2, 9)
    grid._on_pressed(FakeGesture(ix + 6, iy + ih / 2), 1, ix + 6, iy + ih / 2)
    yield
    check_eq(grid.selection.active, (0, 0), "internal link selects its target")
    # not opened
    toasts = []
    orig_toast = win.toast
    win.toast = lambda msg: toasts.append(msg)
    win.open_link("file:///etc/passwd", sheet)
    win.open_link("#Nowhere!A1", sheet)
    win.toast = orig_toast
    check(
        len(toasts) == 2
        and toasts[0] == _("Only web and e-mail links are opened – this link is kept as it is"),
        f"other links are not opened ({toasts})",
    )
    grid.select_range(Range.parse("J2"))
    grid._rebuild_context_menu()
    labels = context_labels(grid)
    check(
        {_("Edit _Link…"), _("Open Li_nk"), _("Remove Lin_k")} <= set(labels),
        "context menu: edit/open/remove link",
    )
    win.activate_action("win.remove-link", None)
    check((1, 9) not in sheet.links and not sheet.style(1, 9).underline, "remove link")
    undo(win, 3)  # remove, internal link, web link
    check(sheet.links == {} and sheet.raw(1, 9) == "", "undo links")
    yield


def notes(ctx):
    """Dialog, marker, tooltip, the active cell's note, hiding notes."""
    win = ctx.win
    grid, sheet = ctx.current()
    from exqui.ui.dialog.note_dialog import NoteDialog

    grid.select_range(Range.parse("B3"))
    grid._rebuild_context_menu()
    labels = context_labels(grid)
    check(
        _("Add N_ote…") in labels and _("Delete Not_e") not in labels,
        f"context menu offers Add Note ({labels})",
    )
    check(
        "<Shift>F2"
        in [
            s.get_trigger().to_string()
            for c in iter_controllers(grid)
            if isinstance(c, Gtk.ShortcutController)
            for s in (c.get_item(i) for i in range(c.get_n_items()))
        ],
        "Shift+F2 edits the note",
    )
    win.activate_action("win.edit-note", None)
    yield
    dialog = win.get_visible_dialog()
    check(
        isinstance(dialog, NoteDialog)
        and dialog.get_title() == _("Add Note")
        and dialog.window_title.get_subtitle() == _("Cell {cell}").format(cell="B3"),
        "note dialog opens",
    )
    if dialog is not None:
        dialog.text_view.get_buffer().set_text("Price from the\n2025 list")
        check(dialog.get_focus() is dialog.text_view, "note text has the focus")
        yield from shot(dialog, "19-note-dialog")
        save = [b for b in find_buttons_in(dialog) if b.get_action_name() == "note.save"]
        check(
            len(save) == 1
            and save[0].has_css_class("pill")
            and save[0].has_css_class("suggested-action")
            and not any(b.get_label() == _("_Cancel") for b in find_buttons_in(dialog)),
            "note dialog: pill Save button, no Cancel button",
        )
        dialog.activate_action("note.save", None)
    yield
    note = sheet.notes.get((2, 1))
    check(note is not None and note.text == "Price from the\n2025 list", f"note saved ({note})")
    check(win.get_visible_dialog() is None, "note dialog closes on save")
    grid.select_range(Range.parse("A1"))
    yield from frames(2)
    yield from shot(win, "19b-note-marker")
    tooltip_x, tooltip_y = center(grid, "B3")

    class FakeTooltip:
        markup = None

        def set_markup(self, m):
            self.markup = m

        def set_text(self, t):
            self.markup = t

        def set_tip_area(self, _r):
            pass

    tip = FakeTooltip()
    check(
        grid._on_query_tooltip(grid, tooltip_x, tooltip_y, False, tip)
        and "2025 list" in tip.markup,
        f"note shown on hover ({tip.markup!r})",
    )
    grid.select_range(Range.parse("B3"))
    yield from frames(2)
    yield from shot(win, "19c-active-note")
    check(
        any("2025 list" in m for m in grid._active_cell_markups()),
        "note of the selected cell is shown",
    )
    tip = FakeTooltip()
    check(
        not grid._on_query_tooltip(grid, tooltip_x, tooltip_y, False, tip),
        "no tooltip repeating the shown note",
    )
    toggles = [
        b
        for b in find_buttons_in(win.toolbar)
        if isinstance(b, Gtk.ToggleButton) and b.get_action_name() == "win.hide-active-note"
    ]
    check(
        len(toggles) == 1
        and not toggles[0].get_active()
        and toggles[0].get_icon_name() == "exqui-comment-no-symbolic"
        and Gtk.IconTheme.get_for_display(win.get_display()).has_icon("exqui-comment-no-symbolic"),
        "toolbar toggle to not show notes when selecting cells (not pressed)",
    )
    check(toggles[0].get_visible(), "note toggle shown while there are notes")
    win.activate_action("win.hide-active-note", None)
    yield from frames(2)
    yield from shot(win, "19d-active-note-hidden")
    check(
        not grid._active_cell_markups()
        and toggles[0].get_active()
        and toggles[0].get_tooltip_text() == _("Do Not Show Notes When Selecting Cells"),
        "toggle pressed: the selected cell's note is not shown",
    )
    for rng in ("B3", "A1"):
        grid.select_range(Range.parse(rng))
        tip = FakeTooltip()
        check(
            grid._on_query_tooltip(grid, tooltip_x, tooltip_y, False, tip)
            and "2025 list" in tip.markup,
            f"toggle pressed: note still shown on hover ({rng} selected)",
        )
    win.activate_action("win.hide-active-note", None)
    grid.select_range(Range.parse("B3"))
    check(
        not toggles[0].get_active()
        and any("2025 list" in m for m in grid._active_cell_markups())
        and not grid._on_query_tooltip(grid, tooltip_x, tooltip_y, False, FakeTooltip()),
        "toggle released: the selected cell's note shown again",
    )
    grid.select_range(Range.parse("B3"))
    grid._rebuild_context_menu()
    labels = context_labels(grid)
    check(
        _("Edit N_ote…") in labels and _("Delete Not_e") in labels,
        "context menu offers Edit/Delete Note",
    )
    key(grid, Gdk.KEY_Delete)  # clear contents keeps the note
    check((2, 1) in sheet.notes, "Delete key keeps the note")
    win.activate_action("win.delete-note", None)
    check((2, 1) not in sheet.notes, "delete note")
    undo(win, 3)  # delete note, clear contents, add note
    check_eq(sheet.notes, {}, "undo notes")
    yield
