# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Sushi authors

# Adapted from https://gitlab.gnome.org/GNOME/sushi/-/tree/main/src/util/source.js
# via Showtime (showtime/util/source.py); Exqui adds the idle variants.

from collections.abc import Callable

from gi.repository import GLib


class SourceId:
    """A wrapper around a GLib source ID that simplifies removing/replacing the source.

    Without an explicit `priority`, timeouts use `GLib.PRIORITY_DEFAULT` and
    idle sources `GLib.PRIORITY_DEFAULT_IDLE`, like `GLib.timeout_add` and
    `GLib.idle_add`.
    """

    def __init__(self, priority: int | None = None) -> None:
        self._id = 0
        self._priority = priority

    @property
    def added(self) -> bool:
        return self._id != 0

    def add_timeout(self, interval: int, fn: Callable[[], None]) -> None:
        """Replace the current source with one created using `GLib.timeout_add`.

        The source is removed after one invocation.
        """
        self._internal_add(False, interval, fn)

    def add_repeated_timeout(self, interval: int, fn: Callable[[], None]) -> None:
        """Equivalent to `add_timeout` but the callback will be repeated."""
        self._internal_add(True, interval, fn)

    def ensure_timeout(self, interval: int, fn: Callable[[], None]) -> None:
        """Add a timeout if one is not already set. See `add_timeout`."""
        if self._id == 0:
            self._internal_add(False, interval, fn)

    def ensure_repeated_timeout(self, interval: int, fn: Callable[[], None]) -> None:
        """Equivalent to `ensure_timeout` but the callback will be repeated."""
        if self._id == 0:
            self._internal_add(True, interval, fn)

    def add_idle(self, fn: Callable[[], None]) -> None:
        """Replace the current source with one created using `GLib.idle_add`.

        The source is removed after one invocation.
        """
        self._internal_add(False, None, fn)

    def ensure_idle(self, fn: Callable[[], None]) -> None:
        """Add an idle source if no source is set. See `add_idle`."""
        if self._id == 0:
            self._internal_add(False, None, fn)

    def remove(self) -> None:
        if self._id != 0:
            GLib.source_remove(self._id)
            self._id = 0

    def _replace(self, source_id: int) -> None:
        self.remove()
        self._id = source_id

    def _internal_add(self, repeated: bool, interval: int | None, fn: Callable[[], None]) -> None:
        """Timeout of `interval` ms, or idle source without an interval."""
        source_id = 0

        def wrapper() -> bool:
            keep = False
            try:
                fn()
                keep = repeated
            finally:
                # fn callback can replace source, guard against that
                if not keep and self._id == source_id:
                    self._id = 0
            return GLib.SOURCE_CONTINUE if keep else GLib.SOURCE_REMOVE

        if interval is None:
            priority = GLib.PRIORITY_DEFAULT_IDLE if self._priority is None else self._priority
            source_id = GLib.idle_add(wrapper, priority=priority)
        else:
            priority = GLib.PRIORITY_DEFAULT if self._priority is None else self._priority
            source_id = GLib.timeout_add(interval, wrapper, priority=priority)
        self._replace(source_id)
