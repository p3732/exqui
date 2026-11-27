# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Letting closed windows and dialogs, with their widgets, be freed.

A widget whose child has a signal connected to one of the widget's methods forms a cycle
through C (child -> closure -> bound method -> widget wrapper -> child) invisible to Python's
GC: PyGObject reports a closure only while the wrapper holds the object's only reference,
which a child in a widget tree never does. GTK 3 disposed destroyed windows, breaking such
cycles; GTK 4 and Adw.Dialog do not.

- `dispose_later`: disposing a closed window or dialog detaches its children, breaking their
  handlers' cycles.
- `connect_weak`, `weak_callback`: for handlers connected in code to objects below the widget
  that Python still references (a template child, built rows, signal groups); disposing
  does not release those.
- Widgets keep no references to their ancestors; they look them up (`get_ancestor`).

Template callbacks (Blueprint) and handlers on the dialog/window itself (disposing drops
them) never form such a cycle.
"""

from gi.repository import GLib, GObject


def dispose_later(obj: GObject.Object) -> None:
    """Dispose `obj` from an idle; code running after that must not use its widgets."""
    # after the other closing handlers and what they started from the main loop; the
    # source keeps the object alive until then
    GLib.idle_add(_dispose, obj)


def _dispose(obj: GObject.Object) -> bool:
    obj.run_dispose()
    return GLib.SOURCE_REMOVE


def weak_callback(method):
    """Function calling `method` (bound to a GObject) without keeping that object alive; a
    no-op returning None once it is gone. For callbacks GTK keeps (signal handlers, signal
    groups, draw functions, list box row factories).

    Holds GObject's own weak ref, not one to the Python wrapper: PyGObject drops a wrapper
    only C references and makes a new one when needed (keeping __dict__), so a
    weakref.WeakMethod would die with the old wrapper and the callback silently stop."""
    owner: GObject.Object = method.__self__
    ref, func = owner.weak_ref(), method.__func__

    def call(*args):
        obj = ref()
        return func(obj, *args) if obj is not None else None

    return call


def connect_weak(obj: GObject.Object, signal: str, method, *extra) -> int:
    """obj.connect(signal, method, *extra) without a strong ref to `method`'s GObject."""
    return obj.connect(signal, weak_callback(method), *extra)
