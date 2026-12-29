# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Window mixin: apply formatting to the selection."""

from collections.abc import Callable
from typing import Protocol

from gi.repository import Gtk, Pango

from ...core.editing import sheet_ops
from ...core.editing.preview import PREVIEW_TIMEOUT
from ...core.text.formatting import cell_type_format
from ..dialog.custom_format_dialog import CustomFormatDialog
from ..grid.view import GridView
from ..util import color_conversion


class FormatHost(Protocol):
    """Host attributes FormatMixin uses beyond Adw.ApplicationWindow."""

    _updating_ui: bool
    toolbar: Gtk.Widget  # ui.toolbar.toolbar.Toolbar
    grid: Callable[[], GridView | None]


class FormatMixin:
    def _border_spec(self) -> str:
        """Border line style and color: "thin" or "thin #rrggbb"."""
        line = self.lookup_action("border-line").get_state().get_string()
        rgba = self.toolbar.cells.border_color.get_rgba()
        return f"{line} {self._hex(rgba)}" if rgba is not None else line

    def _on_align(self, action, param):
        grid = self.grid()
        if grid is None:
            return
        value = param.get_string()
        current = grid.sheet.style(*grid.selection.active).align
        grid.apply_style("Align", align="general" if value == current else value)

    @staticmethod
    def _base_font(grid: GridView) -> Pango.FontDescription:
        """Default cell font in points (the widget's description uses pixels)."""
        settings = Gtk.Settings.get_default()
        desc = Pango.FontDescription.from_string(settings.props.gtk_font_name or "Sans 11")
        if desc.get_size() == 0 or desc.get_size_is_absolute():
            desc.set_size(11 * Pango.SCALE)
        return desc

    _hex = staticmethod(color_conversion.to_hex)

    def _on_valign(self, _action, param):
        grid = self.grid()
        if grid is not None:
            grid.apply_style("Align", valign=param.get_string())

    def _on_font_family(self, button, _pspec):
        grid = self.grid()
        family = button.props.family
        if self._updating_ui or grid is None or not family:
            return
        default = self._base_font(grid).get_family()
        grid.apply_style("Font", font=None if family == default else family)
        grid.grab_focus()

    def _on_font_size(self, spin):
        grid = self.grid()
        if self._updating_ui or grid is None:
            return
        size = spin.get_value()
        default = self._base_font(grid).get_size() / Pango.SCALE
        current = grid.sheet.style(*grid.selection.active).font_size or default
        grid.preview_style(
            "Font Size",
            (size > current) - (size < current),
            self._preview_timeout,
            font_size=None if abs(size - default) < 0.01 else size,
        )
        grid.grab_focus()

    def _preview_timeout(self) -> int | None:
        # closing a section's menu confirms, see _on_section_menu
        menu_open = any(section.popover.get_visible() for section in self.toolbar.sections())
        return None if menu_open else PREVIEW_TIMEOUT

    def _on_color(self, button, _pspec, attr):
        grid = self.grid()
        if self._updating_ui or grid is None:
            return
        grid.apply_style("Color", **{attr: self._hex(button.get_rgba())})
        grid.grab_focus()

    def _change_decimals(self, delta: int) -> None:
        changed = self._decimals_format(delta)
        if changed is not None:
            self.grid().preview_style(
                "Number Format", delta, self._preview_timeout, number_format=changed
            )

    def _decimals_format(self, delta: int) -> str | None:
        grid = self.grid()
        if grid is None:
            return None
        selection = grid.selection
        return sheet_ops.decimals_format(grid.sheet, selection.ranges, selection.active, delta)

    def _on_cell_type(self, kind: str) -> None:
        """Apply a cell type; "custom" opens a format dialog."""
        grid = self.grid()
        if self._updating_ui or grid is None:
            return
        if kind == "custom":
            r, c = grid.selection.active
            dialog = CustomFormatDialog(grid.sheet.style(r, c).number_format, self.locale)
            dialog.connect(
                "chosen", lambda _d, code: grid.apply_style("Number Format", number_format=code)
            )
            dialog.present(self)
            return
        grid.apply_style("Number Format", number_format=cell_type_format(kind, self.locale))
        grid.grab_focus()
