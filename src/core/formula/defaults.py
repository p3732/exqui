# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Omitted optional arguments written into formulas."""

from dataclasses import replace

from .nodes import Call, Number, transform

# function: (required argument count, defaults of the optional ones after them);
# Excel requires these
_DEFAULTS: dict[str, tuple[int, tuple]] = {
    "ROUND": (1, (Number(0.0),)),
    "ROUNDUP": (1, (Number(0.0),)),
    "ROUNDDOWN": (1, (Number(0.0),)),
    "CEILING": (1, (Number(1.0),)),
    "FLOOR": (1, (Number(1.0),)),
}  # fmt: skip


def _filled(node):
    if not isinstance(node, Call):
        return None
    required, defaults = _DEFAULTS.get(node.name.upper().removeprefix("_XLFN."), (0, ()))
    given = len(node.args) - required
    if given < 0 or given >= len(defaults):
        return None
    return replace(node, args=node.args + defaults[given:])


def with_defaults(node):
    return transform(node, _filled)
