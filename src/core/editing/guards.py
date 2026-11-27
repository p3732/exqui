# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Whether an operation may change cells. Joins independent feature checks
(pivot output refused on any sheet, protection only on protected ones)."""

from ..base.address import Range
from ..features import pivots, protection_checks
from ..model.operations import Operation
from ..model.sheet import Sheet


def blocked(sheet: Sheet, operation: Operation, rng: Range | None = None) -> str | None:
    """Why operation on rng is refused, else None. Sheet-level operations:
    protection_checks.structure_blocked."""
    return pivots.blocked(sheet, operation, rng) or protection_checks.blocked(sheet, operation, rng)
