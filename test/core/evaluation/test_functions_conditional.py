# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Conditional aggregates."""

import pytest
from exqui.core.base.values import DIV0
from helpers import make, val

CELLS = {"A1": "x", "A2": "y", "A3": "x", "B1": "1", "B2": "2", "B3": "=1/0"}


def ev(formula):
    _doc, sheet = make({**CELLS, "Z99": formula})
    return val(sheet, "Z99")


@pytest.mark.parametrize(("formula", "expected"), [
    ('=SUMIFS(B1:B3,A1:A3,"x")', DIV0),  # error in a matching cell
    ('=SUMIFS(B1:B3,A1:A3,"y")', 2),
    ('=AVERAGEIFS(B1:B3,A1:A3,"z")', DIV0),  # nothing matches
])  # fmt: skip
def test_conditional_aggregates(formula, expected):
    assert ev(formula) == expected
