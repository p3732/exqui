# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

from exqui.core.base.address import MAX_COLS, MAX_ROWS, Range, clamp_cell


def test_subtract():
    a = Range.parse("B2:D6")
    assert a.subtract(Range.parse("F1:G2")) == [a]  # apart
    assert a.subtract(Range.parse("A1:E9")) == []  # covered
    pieces = a.subtract(Range.parse("C4"))  # a hole: above, below, left, right of it
    assert [p.to_a1() for p in pieces] == ["B2:D3", "B5:D6", "B4", "D4"]
    pieces = Range.parse("B2:C4").subtract(Range.parse("C3:E5"))
    assert sorted(p.to_a1() for p in pieces) == ["B2:C2", "B3:B4"]
    assert sum(p.size for p in a.subtract(Range.parse("C3:F4"))) == a.size - 4


def test_contains_range():
    a = Range.parse("B2:D6")
    assert a.contains_range(a) and a.contains_range(Range.parse("C3:D4"))
    assert not a.contains_range(Range.parse("C3:E4"))  # sticks out
    assert not Range.parse("C3").contains_range(a)


def test_clamp_cell():
    assert clamp_cell(-1, -5) == (0, 0)
    assert clamp_cell(MAX_ROWS, MAX_COLS + 3) == (MAX_ROWS - 1, MAX_COLS - 1)
    assert clamp_cell(4, 7) == (4, 7)
