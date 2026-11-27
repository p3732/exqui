# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Shared span arithmetic for inserted/deleted rows and columns."""

import pytest
from exqui.core.base.address import delete_span, insert_span


@pytest.mark.parametrize(
    "span,index,count,expected",
    [
        ((2, 4), 0, 1, (3, 5)),  # before: moves
        ((2, 4), 2, 1, (3, 5)),  # at the start: moves
        ((2, 4), 3, 2, (2, 6)),  # inside: grows
        ((2, 4), 4, 1, (2, 5)),  # at the end line: grows
        ((2, 4), 5, 1, (2, 4)),  # after: unchanged
    ],
)
def test_insert_span(span, index, count, expected):
    for overflow in ("clip", "drop"):
        assert insert_span(*span, index, count, 9, overflow) == expected


@pytest.mark.parametrize(
    "span,index,count,clip,drop",
    [
        ((7, 8), 0, 1, (8, 9), (8, 9)),  # just fits
        ((7, 8), 0, 2, (9, 9), None),  # partly pushed off
        ((7, 8), 0, 3, None, None),  # completely pushed off
        ((2, 8), 5, 3, (2, 9), None),  # grows past the end
    ],
)
def test_insert_span_overflow(span, index, count, clip, drop):
    assert insert_span(*span, index, count, 9, "clip") == clip
    assert insert_span(*span, index, count, 9, "drop") == drop


@pytest.mark.parametrize(
    "span,index,count,expected",
    [
        ((2, 4), 6, 1, (2, 4)),  # after: unchanged
        ((2, 4), 0, 2, (0, 2)),  # before: moves back
        ((2, 4), 2, 3, None),  # exactly deleted
        ((2, 4), 1, 5, None),  # covered
        ((2, 4), 3, 1, (2, 3)),  # inside: shrinks
        ((2, 4), 1, 2, (1, 2)),  # start deleted
        ((2, 4), 4, 3, (2, 3)),  # end deleted
        ((3, 3), 3, 1, None),  # single line
    ],
)
def test_delete_span(span, index, count, expected):
    assert delete_span(*span, index, count) == expected
