# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Selection count, sum and average, or a status text (search, filter) instead."""

from gi.repository import Gtk

from ...core.editing.navigation import SelectionStats


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/selection_indicator.ui")
class SelectionIndicator(Gtk.Stack):
    __gtype_name__ = "ExquiSelectionIndicator"

    selection_frame = Gtk.Template.Child()
    count_label = Gtk.Template.Child()
    values_box = Gtk.Template.Child()
    sum_label = Gtk.Template.Child()
    average_label = Gtk.Template.Child()
    status_label = Gtk.Template.Child()

    def show_text(self, text: str) -> None:
        """Show text instead of statistics."""
        self.status_label.set_text(text)
        self.status_label.set_tooltip_text(text)
        self.set_visible_child_name("text")

    def show_stats(self, stats: SelectionStats | None) -> None:
        """None: only the empty selection frame."""
        self.count_label.set_text(stats.count if stats is not None else "")
        self.count_label.set_has_tooltip(stats is not None)
        total, average = (stats.sum, stats.average) if stats is not None else (None, None)
        for label, symbol, value in (
            (self.sum_label, "Σ", total),
            (self.average_label, "∅", average),
        ):
            label.set_text(f"{symbol} {value}" if value is not None else "")
            label.set_visible(value is not None)
        self.values_box.set_visible(total is not None or average is not None)
        self.set_visible_child_name("selection")
