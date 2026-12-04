# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""IS* functions."""

from helpers import make, val


def ev(formula, **cells):
    _doc, sheet = make({**cells, "Z99": formula})
    return val(sheet, "Z99")


def test_failed_implicit_intersection_is_tested():
    assert ev("=@ISERROR(A1:A2)") is True
    assert ev("=@ISNUMBER(A1:A2)", A1="1", A2="2") is False
