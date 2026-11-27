# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Generated names: Sheet1, Table2, Column3, ..."""

from collections.abc import Callable


def unique_name(base: str, is_taken: Callable[[str], bool], start: int = 1) -> str:
    """base followed by the first number from `start` whose name is free."""
    i = start
    while is_taken(f"{base}{i}"):
        i += 1
    return f"{base}{i}"
