# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Cell/picture link dialog."""

from gi.repository import Adw, Gtk

from ...core.base.address import cell_name
from ...core.editing import sheet_ops
from ...core.features import linking
from ...core.model.hyperlink import Hyperlink
from ...core.text.userinput import edit_text
from ..util.feedback import mark_error


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/link_dialog.ui")
class LinkDialog(Adw.Dialog):
    """Addresses completed like other spreadsheets: www.… → https://,
    name@host → mailto:, A1 / Sheet!A1 → place in the workbook."""

    __gtype_name__ = "ExquiLinkDialog"

    window_title: Adw.WindowTitle = Gtk.Template.Child()
    group: Adw.PreferencesGroup = Gtk.Template.Child()
    address_row: Adw.EntryRow = Gtk.Template.Child()
    text_row: Adw.EntryRow = Gtk.Template.Child()
    tooltip_row: Adw.EntryRow = Gtk.Template.Child()
    apply_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self, window, picture: bool = False, **kwargs):
        """picture: edit the selected picture's link instead of the cell's."""
        super().__init__(**kwargs)
        self.document = window.document
        self.workbook = window.workbook
        self.loc = window.locale
        self.grid = grid = window.grid()
        self.sheet = grid.sheet
        self.row, self.col = grid.selection.active
        self.picture = grid.selected_drawing() if picture else None
        if self.picture is not None:
            link = self.picture.link
            subtitle = self.picture.name or _("Picture")
        else:
            link = self.sheet.links.get((self.row, self.col))
            subtitle = _("Cell {cell}").format(cell=cell_name(self.row, self.col))
        self.set_title(_("Edit Link") if link else _("Add Link"))
        self.window_title.set_title(self.get_title())
        self.window_title.set_subtitle(subtitle)
        cell = self.sheet.cell(self.row, self.col)
        # formula cells: leave text empty so the formula is kept
        self._text = "" if cell is None or cell.raw.startswith("=") else edit_text(cell, self.loc)
        self.text_row.set_text(self._text)
        self.text_row.set_visible(self.picture is None)  # pictures show no text
        if link is not None:
            shown = link.target[1:] if link.internal else link.target
            self.address_row.set_text(shown)
            self.tooltip_row.set_text(link.tooltip)
        self.on_changed()

    def _target(self) -> str | None:
        """Normalized address; None if unusable."""
        target = linking.normalized(self.address_row.get_text())
        if not target:
            return None
        if target.startswith("#"):
            try:
                linking.resolve(self.workbook, self.sheet, target)
            except ValueError:
                return None
        return target

    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        target = self._target()
        typed = self.address_row.get_text().strip()
        self.apply_button.set_sensitive(target is not None)
        mark_error(self.address_row, typed and target is None)
        if target is None:
            hint = _("A web or e-mail address, or a place in this workbook: Sheet2!A1, #Name")
        elif target.startswith("#"):
            hint = _("Selects {target} in this workbook").format(target=target[1:])
        elif linking.opens_externally(target):
            hint = _("Opens {target}").format(target=target)
        else:
            hint = _("{target} – kept, but links of this kind are not opened by Exqui").format(
                target=target
            )
        self.group.set_description(hint)

    @Gtk.Template.Callback()
    def on_apply(self, *_args):
        target = self._target()
        if target is None:
            return
        tooltip = self.tooltip_row.get_text().strip()
        if self.picture is not None:
            self.grid.set_drawing_link(Hyperlink(target, tooltip))
            self.close()
            return
        text = self.text_row.get_text()
        command = sheet_ops.set_link(
            self.sheet,
            self.row,
            self.col,
            target,
            "" if text == self._text else text,
            tooltip,
        )
        if command is not None:
            self.document.execute(command)
        self.close()

    @Gtk.Template.Callback()
    def on_cancel(self, *_args):
        self.close()
