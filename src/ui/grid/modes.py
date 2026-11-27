# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Enums shared by the grid mixins and the window."""

from enum import StrEnum


class DragMode(StrEnum):
    """What a pointer drag on the grid does."""

    CELLS = "cells"  # extend the selection
    ROWS = "rows"
    COLS = "cols"
    PICK = "pick"  # pick a reference while editing a formula
    FILL = "fill"  # autofill handle
    RESIZE = "resize"  # row/column border
    DRAWING = "drawing"  # move, resize, rotate or crop a picture or chart


class ProtectedCells(StrEnum):
    """Cells to protection-check for an action."""

    SELECTION = "selection"
    ACTIVE = "active"
    ROWS = "rows"  # whole rows of the selection
    COLS = "cols"  # whole columns of the selection
    SORT = "sort"  # the sort target
