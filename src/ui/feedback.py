"""Feedback to the user, shared by widgets and dialogs: the error style of an input, alerts
whose answer runs an action."""

from gi.repository import Gtk


def mark_error(widget: Gtk.Widget, error: bool) -> None:
    """Toggle the error style."""
    if error:
        widget.add_css_class("error")
    else:
        widget.remove_css_class("error")


def present_alert(dialog, parent: Gtk.Widget, actions: dict) -> None:
    """Present an Adw.AlertDialog; the answer's entry in `actions`
    {response id: callable()} runs, other answers (cancel) do nothing."""

    def on_response(_dialog, response):
        action = actions.get(response)
        if action is not None:
            action()

    dialog.connect("response", on_response)
    dialog.present(parent)
