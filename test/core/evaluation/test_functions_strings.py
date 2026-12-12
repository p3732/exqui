# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Text functions."""

import pytest
from exqui.core.base.values import NA, VALUE
from helpers import make, val


def ev(formula, **cells):
    _doc, sheet = make({**cells, "Z99": formula})
    return val(sheet, "Z99")


@pytest.mark.parametrize(("formula", "expected"), [
    ('=CONCATENATE("a",1,TRUE)', "a1TRUE"),
    ('=LEFT("abc",-1)', VALUE), ('=LEFT("abc",0)', ""),
    ('=RIGHT("abc",-1)', VALUE), ('=RIGHT("abc",0)', ""), ('=RIGHT("abc",5)', "abc"),
    ('=MID("abc",0,1)', VALUE), ('=MID("abc",1,-1)', VALUE), ('=MID("abc",3,5)', "c"),
    ('=LOWER("AbC")', "abc"),
    ('=REPT("ab",3)', "ababab"), ('=REPT("ab",0)', ""), ('=REPT("ab",-1)', VALUE),
    ('=FIND("b","abc",0)', VALUE), ('=FIND("b","abc",5)', VALUE), ('=FIND("","abc",4)', 4),
    ('=FIND("B","abc")', VALUE),  # case-sensitive
    ('=SEARCH("b","abc",0)', VALUE), ('=SEARCH("b","abc",5)', VALUE), ('=SEARCH("x","abc")', VALUE),
    ('=SUBSTITUTE("abc","","x")', "abc"),
    ('=SUBSTITUTE("a-b-c","-","+")', "a+b+c"),
    ('=SUBSTITUTE("a-b","-","+",0)', VALUE),
    ('=SUBSTITUTE("a-b","-","+",2)', "a-b"),  # no 2nd instance
    ('=CHAR(0)', VALUE), ('=CHAR(256)', VALUE), ('=CHAR(128)', "€"),
    ('=CODE("")', VALUE), ('=CODE("€")', 128),
    ('=TEXTBEFORE("a-b","-",0)', VALUE),
])  # fmt: skip
def test_text_functions(formula, expected):
    assert ev(formula) == expected


@pytest.mark.parametrize(("formula", "expected"), [
    ("=VALUE(A1)", 2.5),  # a number stays
    ('=VALUE("1e3")', 1000),
    ('=VALUE("abc")', VALUE),
    ("=VALUE(TRUE)", VALUE),
    ('=TEXT("12","0.0")', "12.0"),  # numeric text is formatted
    ('=TEXT("abc","0.0")', "abc"),  # other text unchanged
])  # fmt: skip
def test_value_and_text(formula, expected):
    assert ev(formula, A1="2.5") == expected


def test_textafter_not_found_is_na():
    assert ev('=TEXTAFTER("abc","-")') == NA


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        ('=TEXTAFTER("a-b-c","x",,,,"none")', "none"),
        ('=TEXTAFTER("a-b-c","-",,,,"none")', "b-c"),
        ('=TEXTBEFORE("a-b-c","-",,1)', "a"),
    ],
)
def test_omitted_arguments_take_their_defaults(formula, expected):
    assert ev(formula) == expected


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        ('=UPPER("straße")', "STRAßE"),
        ('=UPPER("äöü")', "ÄÖÜ"),
        ('=PROPER("ßtraße hallo")', "ßtraße Hallo"),
    ],
)
def test_case_changes_letter_by_letter(formula, expected):
    assert ev(formula) == expected
