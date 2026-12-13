# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Built-in spreadsheet functions.

Eager functions get evaluated args (scalars, or Grids for references/arrays);
lazy ones (IF, IFERROR, ...) get the AST nodes and evaluate them themselves.
"""

# importing registers the functions
from . import (  # noqa: F401
    arrays,
    conditional,
    date,
    financial,
    info,
    lambdas,
    logical,
    lookup,
    math,
    stats,
    strings,
)
from ._registry import (
    FUNCTIONS,
    Function,
    alias,
    boolean,
    builtin,
    integer,
    iter_numbers,
    iter_values,
    num,
    text,
)

__all__ = [
    "alias",
    "boolean",
    "builtin",
    "Function",
    "FUNCTIONS",
    "integer",
    "iter_numbers",
    "iter_values",
    "num",
    "text",
]
