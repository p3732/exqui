# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Names of the operations that features may refuse."""

from enum import StrEnum


class Operation(StrEnum):
    """A change to a sheet's cells or objects."""

    EDIT = "edit"  # cell contents
    FORMAT = "format"
    FORMAT_ROWS = "format_rows"  # height, hide/show
    FORMAT_COLUMNS = "format_columns"
    INSERT_ROWS = "insert_rows"
    INSERT_COLUMNS = "insert_columns"
    DELETE_ROWS = "delete_rows"
    DELETE_COLUMNS = "delete_columns"
    LINK = "link"  # may change cell text and look
    SORT = "sort"
    FILTER = "filter"  # use existing filters
    NOTE = "note"
    DRAWING = "drawing"
    INSERT_CELLS = "insert_cells"
    MERGE = "merge"
    FILTER_BUTTONS = "filter_buttons"  # add/remove filters
    TABLE = "table"
    CONDITIONAL = "conditional"
    VALIDATION = "validation"
    CELL_PROTECTION = "cell_protection"  # locked flags of cells
    SCENARIO = "scenario"  # add, edit, delete scenarios
    PIVOT = "pivot"  # create, change, delete pivot tables


class SheetOperation(StrEnum):
    """A change to the workbook's sheets (blocked by structure protection)."""

    ADD = "add_sheet"
    DELETE = "delete_sheet"
    RENAME = "rename_sheet"
    MOVE = "move_sheet"
    HIDE = "hide_sheet"  # and show
