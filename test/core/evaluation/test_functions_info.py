# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""IS* functions."""

import pytest
from exqui.core.editing.commands import SetName
from exqui.core.editing.document import Document
from helpers import make, ref_target, val


def ev(formula, **cells):
    _doc, sheet = make({**cells, "Z99": formula})
    return val(sheet, "Z99")


def test_failed_implicit_intersection_is_tested():
    assert ev("=@ISERROR(A1:A2)") is True
    assert ev("=@ISNUMBER(A1:A2)", A1="1", A2="2") is False


@pytest.mark.parametrize(("formula", "expected"), [
    ("=ISREF(A1)", True),
    ("=ISREF(A1:B3)", True),  # one result, not lifted
    ("=ISREF((A1,C1))", True),
    ("=ISREF(Sheet1:Sheet1!A1)", True),
    ("=ISREF(Data)", True),
    ("=ISREF(OFFSET(A1,1,1))", True),
    ("=ISREF(A1:A3 B2:C2)", False),  # empty intersection: #NULL!
    ("=ISREF(1)", False),
    ('=ISREF("A1")', False),
    ("=ISREF({1,2})", False),
    ("=ISREF(1/0)", False),
    ("=ISREF(#REF!)", False),
    ("=ISREF(Missing!A1)", False),
    ("=ISREF(NoSuchName)", False),
])  # fmt: skip
def test_isref(formula, expected):
    doc = Document()
    doc.execute(SetName("Data", ref_target("A1:A3", "Sheet1")))
    _doc, sheet = make({"A1": "1", "Z99": formula}, doc)
    assert val(sheet, "Z99") is expected
