"""Window mixin: apply formatting to the selection."""

from typing import Callable, Protocol

from gi.repository import Gtk, Pango

from ...core.presentation.formatting import cell_type_format, change_decimals
from ..dialog.custom_format_dialog import CustomFormatDialog
from ..grid.view import GridView
from ..paint import colors


class FormatHost(Protocol):
    """Host attributes FormatMixin uses beyond Adw.ApplicationWindow (checked by UI smoke test)."""

    _updating_ui: bool
    toolbar: Gtk.Widget  # ui.toolbar.Toolbar (border_color)
    grid: Callable[[], GridView | None]


class FormatMixin:
    def _border_spec(self) -> str:
        """Current border line style and colour ("thin" or "thin #rrggbb")."""
        line = self.lookup_action("border-line").get_state().get_string()
        rgba = self.toolbar.border_color.get_rgba()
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
        """Default cell font sized in points (the widget's own description uses pixels)."""
        settings = Gtk.Settings.get_default()
        desc = Pango.FontDescription.from_string(settings.props.gtk_font_name or "Sans 11")
        if desc.get_size() == 0 or desc.get_size_is_absolute():
            desc.set_size(11 * Pango.SCALE)
        return desc

    _rgba = staticmethod(colors.rgba)
    _hex = staticmethod(colors.to_hex)

    def _on_valign(self, _action, param):
        grid = self.grid()
        if grid is not None:
            grid.apply_style("Align", valign=param.get_string())

    def _on_font_family(self, button, _pspec):
        grid = self.grid()
        desc = button.get_font_desc()
        if self._updating_ui or grid is None or desc is None:
            return
        family = desc.get_family()
        default = self._base_font(grid).get_family()
        if not family:
            return
        grid.apply_style("Font", font=None if family == default else family)
        grid.grab_focus()

    def _on_font_size(self, spin):
        grid = self.grid()
        if self._updating_ui or grid is None:
            return
        size = spin.get_value()
        default = self._base_font(grid).get_size() / Pango.SCALE
        grid.apply_style("Font Size", font_size=None if abs(size - default) < 0.01 else size)
        grid.grab_focus()

    def _on_color(self, button, _pspec, attr):
        grid = self.grid()
        if self._updating_ui or grid is None:
            return
        grid.apply_style("Color", **{attr: self._hex(button.get_rgba())})
        grid.grab_focus()

    def _change_decimals(self, delta: int) -> None:
        """Add (delta > 0) or remove decimals in the active cell's format and apply
        it to the selection; General starts from the displayed value."""
        grid = self.grid()
        if grid is None:
            return
        r, c = grid.selection.active
        current = grid.sheet.style(r, c).number_format
        changed = change_decimals(current, delta, grid.sheet.value(r, c))
        if changed != current:
            grid.apply_style("Number Format", number_format=changed)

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
