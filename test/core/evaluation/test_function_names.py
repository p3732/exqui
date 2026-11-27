# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Built-in function names (core/formula) and their implementations (core/evaluation)."""

from exqui.core.evaluation.functions import FUNCTIONS
from exqui.core.formula import parse_formula, to_formula
from exqui.core.formula.function_names import FunctionName


def test_every_name_is_implemented():
    assert set(FUNCTIONS) == set(FunctionName)


def test_builtin_names_are_upper_cased():
    assert to_formula(parse_formula("=sum(1,2)")) == "=SUM(1,2)"
    assert to_formula(parse_formula("=ceiling.math(1)")) == "=CEILING.MATH(1)"
    assert to_formula(parse_formula("=myFunc(1)")) == "=myFunc(1)"
