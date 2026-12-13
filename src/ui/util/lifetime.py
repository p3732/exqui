# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors
# human-comments-only

"""Functionality to free widgets with cyclic references, e.g. windows and dialogs.

Connecting a child's signal to a widget's method forms a cycle, invisible to Python
(child -> closure -> bound method -> widget wrapper -> child). PyGObject reports a
closure only while the wrapper holds the object's only reference (which a child in a
widget tree never does), so Python's garbage collector can never resolve this cycle.
Template callbacks and handlers on the widget itself never form such a cycle, so they
don't need any workaround.

These methods can help work around this issue. For them to work, widgets can not keep
referencess to their ancestors, they look them up with `get_ancestor` instead.
"""

import gc

from gi.repository import GLib, GObject

_collect_pending = False


def dispose_later(obj: GObject.Object) -> None:
    """On idle disposes `obj` and frees it via garbage collection.
    `obj` or its widgets must not be used after this call."""
    global _collect_pending
    GLib.idle_add(_dispose, obj)
    if not _collect_pending:
        # Lower priority makes this run after all pending disposes finished
        _collect_pending = True
        GLib.idle_add(_collect, priority=GLib.PRIORITY_LOW)


def _dispose(obj: GObject.Object) -> bool:
    obj.run_dispose()
    return GLib.SOURCE_REMOVE


def _collect() -> bool:
    global _collect_pending
    _collect_pending = False
    gc.collect()
    return GLib.SOURCE_REMOVE


def weak_callback(method):
    """Calls bound `method` as long as the method's GObject exists, a no-op otherwise.
    Only holds a (GObject) weak reference"""
    owner: GObject.Object = method.__self__
    ref, func = owner.weak_ref(), method.__func__

    def call(*args):
        obj = ref()
        return func(obj, *args) if obj is not None else None

    return call


def connect_weak(obj: GObject.Object, signal: str, method, *extra) -> int:
    """Connect using `weak_callback`."""
    return obj.connect(signal, weak_callback(method), *extra)
