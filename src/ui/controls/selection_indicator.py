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
    sum_label = Gtk.Template.Child()
    average_label = Gtk.Template.Child()
    status_label = Gtk.Template.Child()

    def show_text(self, text: str) -> None:
        """Show text instead of statistics ("" for nothing)."""
        self.status_label.set_text(text)
        self.status_label.set_tooltip_text(text or None)
        self.set_visible_child_name("text")

    def show_stats(self, stats: SelectionStats) -> None:
        self.count_label.set_text(stats.count)
        for label, symbol, value in (
            (self.sum_label, "Σ", stats.sum),
            (self.average_label, "∅", stats.average),
        ):
            label.set_text(f"{symbol} {value}" if value is not None else "")
        # average alone: vertically centered (both empty: both kept for the width)
        self.sum_label.set_visible(stats.sum is not None or stats.average is None)
        self.set_visible_child_name("selection")
