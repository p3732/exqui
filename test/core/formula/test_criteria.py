# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""COUNTIF-style criteria and wildcards."""

import pytest
from exqui.core.base.values import CellError, FormulaError
from exqui.core.formula.criteria import make_criterion, wildcard_regex

NA = CellError("#N/A")
VALUES = [None, "", 0, 1, 2.5, 5, -3, True, False, "5", "apple", "Apple", "b", "a*", NA]  # fmt: skip


def matches(crit, values=VALUES):
    pred = make_criterion(crit)
    return [v for v in values if pred(v)]


# wildcard_regex


@pytest.mark.parametrize(
    ("pattern", "text", "full"),
    [
        ("a*", "apple", True),
        ("a*", "a", True),
        ("a*", "banana", False),
        ("*an*", "banana", True),
        ("?", "x", True),
        ("?", "", False),
        ("?", "xy", False),
        ("b?t", "bat", True),
        ("b?t", "boot", False),
        ("APPLE", "apple", True),  # case-insensitive
        ("a*", "a\nb", True),  # * spans line breaks
        ("~*", "*", True),  # ~ escapes * ? ~
        ("~*", "x", False),
        ("~?", "?", True),
        ("~?", "x", False),
        ("~~", "~", True),
        ("a~", "a~", True),  # trailing ~ is literal
        ("~a", "a", True),  # ~ before others is dropped
        ("1.5", "1.5", True),  # regex characters are literal
        ("1.5", "105", False),
        ("(a)+[b]", "(a)+[b]", True),
        ("", "", True),
    ],
)  # fmt: skip
def test_wildcard_regex(pattern, text, full):
    assert (wildcard_regex(pattern).fullmatch(text) is not None) == full


def test_wildcard_regex_search_finds_inside():
    assert wildcard_regex("p?e").search("apple").start() == 2


# make_criterion: number/boolean criteria


def test_number_criterion_matches_numbers_only():
    assert matches(5) == [5]
    assert matches(0) == [0]  # not None, "", False
    assert matches(1.0) == [1]  # not True


def test_boolean_criterion_matches_booleans_only():
    assert matches(True) == [True]  # not 1
    assert matches(False) == [False]  # not 0, None


def test_error_criterion_raises_its_error():
    with pytest.raises(FormulaError) as info:
        make_criterion(NA)
    assert info.value.error is NA


# make_criterion: numeric operands


@pytest.mark.parametrize(
    ("crit", "expected"),
    [
        ("5", [5, "5"]),  # "=" also matches numeric text
        ("=5", [5, "5"]),
        (" 5 ", [5, "5"]),
        ("5.0", [5, "5"]),
        ("5e0", [5, "5"]),
        (">2", [2.5, 5]),  # text never compares greater or less
        (">=2.5", [2.5, 5]),
        ("<1", [0, -3]),
        ("<=1", [0, 1, -3]),
        ("<>5", [None, "", 0, 1, 2.5, -3, True, False, "5", "apple", "Apple", "b", "a*", NA]),
        ("=-3", [-3]),
        ("1", [1]),  # not True
    ],
)  # fmt: skip
def test_numeric_operand(crit, expected):
    assert matches(crit) == expected


# make_criterion: TRUE/FALSE operands


@pytest.mark.parametrize(
    ("crit", "expected"),
    [
        ("TRUE", [True]),
        ("true", [True]),
        ("=FALSE", [False]),
        ("<>TRUE", [None, "", 0, 1, 2.5, 5, -3, False, "5", "apple", "Apple", "b", "a*", NA]),
        ("<>false", [None, "", 0, 1, 2.5, 5, -3, True, "5", "apple", "Apple", "b", "a*", NA]),
    ],
)  # fmt: skip
def test_boolean_operand(crit, expected):
    assert matches(crit) == expected


@pytest.mark.parametrize(
    ("crit", "expected"),
    [(">FALSE", [True]), (">=FALSE", [True, False]), ("<TRUE", [False]), (">TRUE", []), ("<false", [])],
)  # fmt: skip
def test_boolean_ordering_matches_booleans_only(crit, expected):
    assert matches(crit) == expected


# make_criterion: empty criteria


@pytest.mark.parametrize("crit", ["", "=", None])
def test_empty_criterion_matches_empty_cells(crit):
    assert matches(crit) == [None, ""]


def test_not_empty_criterion():
    assert matches("<>") == [v for v in VALUES if v not in (None, "")]


# make_criterion: text operands


@pytest.mark.parametrize(
    ("crit", "expected"),
    [
        ("apple", ["apple", "Apple"]),  # case-insensitive, whole text
        ("=APPLE", ["apple", "Apple"]),
        ("app", []),
        ("a*", ["apple", "Apple", "a*"]),
        ("a~*", ["a*"]),
        ("?", ["5", "b"]),  # text only
        ("*", ["", "5", "apple", "Apple", "b", "a*"]),  # any text, also ""
        ("<>apple", [None, "", 0, 1, 2.5, 5, -3, True, False, "5", "b", "a*", NA]),
        ("<>a*", [None, "", 0, 1, 2.5, 5, -3, True, False, "5", "b", NA]),
    ],
)  # fmt: skip
def test_text_operand(crit, expected):
    assert matches(crit) == expected


@pytest.mark.parametrize(
    ("crit", "expected"),
    [
        (">b", []),
        (">=b", ["b"]),
        (">a", ["apple", "Apple", "b", "a*"]),
        ("<b", ["", "5", "apple", "Apple", "a*"]),
        ("<=APPLE", ["", "5", "apple", "Apple", "a*"]),
        (">a*", ["apple", "Apple", "b"]),  # no wildcards in ordering
    ],
)  # fmt: skip
def test_text_ordering_matches_text_only(crit, expected):
    assert matches(crit) == expected


def test_operators_are_read_longest_first():
    values = ["<", "=", ">", "=x", "x"]
    assert matches("<>=x", values) == ["<", "=", ">", "x"]  # "<>" then "=x", not "<" ">=x"
    assert matches("==x", values) == ["=x"]  # "=" then "=x"
    assert matches(">=x", values) == ["x"]  # ">=" then "x", not ">" "=x"
