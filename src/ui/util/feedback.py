# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""User feedback: an input's error style, alerts whose answer runs an action."""

from gi.repository import Gtk


def mark_error(widget: Gtk.Widget, error: bool) -> None:
    """Toggle the error style."""
    if error:
        widget.add_css_class("error")
    else:
        widget.remove_css_class("error")


def present_alert(dialog, parent: Gtk.Widget, actions: dict) -> None:
    """Present an Adw.AlertDialog; runs the answer's entry in `actions` {response id:
    callable()}, other answers (cancel) do nothing."""

    def on_response(_dialog, response):
        action = actions.get(response)
        if action is not None:
            action()

    dialog.connect("response", on_response)
    dialog.present(parent)
