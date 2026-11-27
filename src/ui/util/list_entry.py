# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Items of dialog lists (a Gio.ListStore in their Blueprint)."""

from gi.repository import GObject


class ListEntry(GObject.Object):
    """A list row's text (`title`, `subtitle`) and the model object it stands for (`value`,
    a plain attribute: rows hand it back to the dialog)."""

    __gtype_name__ = "ExquiListEntry"

    title = GObject.Property(type=str, default="")
    subtitle = GObject.Property(type=str, default="")

    def __init__(self, title: str, subtitle: str = "", value=None):
        super().__init__(title=title, subtitle=subtitle)
        self.value = value


def show_entries(store, entries: list[ListEntry]) -> None:
    """Replace the entries of Gio.ListStore `store` in one change."""
    store.splice(0, store.get_n_items(), entries)
