# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Selection operations: user intent -> undoable command.

None: nothing to do; OperationError carries a user message.
"""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace

from ..base.address import MAX_COLS, MAX_ROWS, Axis, Range
from ..base.values import format_general, is_number
from ..features import filters, validation
from ..features.linking import with_link_look
from ..formula import ParseError, defaults, excel_compat, parse_formula, to_formula
from ..model import positions, tables
from ..model.borders import DIAGONALS, SIDES, style_key
from ..model.filter_state import AutoFilter
from ..model.hyperlink import Hyperlink
from ..model.notes import Note
from ..model.protection import LOCK_CELLS
from ..model.sheet import DEFAULT_STYLE, Content, Sheet
from ..text.formatting import GENERAL, TEXT, change_decimals, is_date_format
from ..text.localization import CANONICAL, NumberLocale
from ..text.userinput import is_formula_text, literal_raw, to_raw
from . import sorting
from .autofill import fill
from .clipboard import Block, Extras, Parts, clip_to_used, parse_tsv, paste_parts
from .commands import (  # OperationError: re-exported
    Chain,
    Command,
    DeleteLines,
    InsertLines,
    MoveCells,
    OperationError,
    ReapplyFilters,
    SetAutoFilter,
    SetCells,
    SetFreeze,
    SetHidden,
    SetLineLocks,
    SetLinks,
    SetMerges,
    SetNotes,
    SetSheetProtection,
    SetTables,
    SetValidation,
    Transaction,
)
from .navigation import current_region
from .table_ops import table_input, with_table

# styling a huge selection (whole columns) only touches the used area
STYLE_CELL_LIMIT = 200_000


# one range, or the ranges of a multiple selection
Ranges = Range | Sequence[Range]


def as_ranges(ranges: Ranges) -> list[Range]:
    return [ranges] if isinstance(ranges, Range) else list(ranges)


def _set_cells(sheet: Sheet, changes: dict, label: str) -> Command | None:
    return SetCells(sheet, changes, label) if changes else None


def _used_cells(sheet: Sheet, ranges: Ranges) -> Iterator:
    """(row, col, cell) of the used cells in ranges, each cell once."""
    seen = set()
    for rng in as_ranges(ranges):
        for r, c, cell in list(sheet.iter_range(rng)):
            if (r, c) not in seen:
                seen.add((r, c))
                yield r, c, cell


# ---------------------------------------------------------------- content


def style_range(sheet: Sheet, rng: Range) -> Range:
    """Part of rng that styling affects (only the used area if huge)."""
    return clip_to_used(sheet, rng) if rng.size > STYLE_CELL_LIMIT else rng


def _restyle_cells(sheet: Sheet, changes: dict, label: str) -> Command | None:
    """Apply {(row, col): style changes}, skipping unchanged cells."""
    out = {}
    for (r, c), attrs in changes.items():
        cell = sheet.cell(r, c)
        raw, style = (cell.raw, cell.style) if cell else ("", DEFAULT_STYLE)
        new = style.with_(**attrs)
        if new != style:
            out[(r, c)] = Content(raw, new)
    return _set_cells(sheet, out, label)


def restyle(sheet: Sheet, rng: Ranges, label: str = "Format", **changes) -> Command | None:
    """Change style attributes of the cells in rng."""
    cells = {}
    for part in as_ranges(rng):
        cells.update(dict.fromkeys(style_range(sheet, part).cells(), changes))
    return _restyle_cells(sheet, cells, label)


def decimals_format(sheet: Sheet, rng: Ranges, active: tuple[int, int], delta: int) -> str | None:
    """Returns the format that shows `delta` more decimals, based on the active cell or else on
    the first number. Returns None if this would not change any shown number."""
    eligible: dict[str, bool] = {}  # per format, the check is slow

    def is_decimal(cell) -> bool:
        if not is_number(cell.value):
            return False
        fmt = cell.style.number_format
        if fmt not in eligible:
            eligible[fmt] = fmt.strip() != TEXT and not is_date_format(fmt)
        return eligible[fmt]

    def numbers() -> Iterator:
        return (
            cell
            for part in as_ranges(rng)
            for _r, _c, cell in sheet.iter_range(part)
            if is_decimal(cell)
        )

    def is_general(fmt: str) -> bool:
        return fmt.strip().lower() == GENERAL.lower()

    start = sheet.cell(*active)
    if start is None or not is_decimal(start):
        start = next(numbers(), None)
    if start is None:
        return None
    changed = change_decimals(start.style.number_format, delta, start.value)
    for cell in numbers():
        fmt = cell.style.number_format
        if (cell.value % 1 != 0 or changed != "0") if is_general(fmt) else fmt != changed:
            return changed
    return None


def own_protection(sheet: Sheet, protect, label: str) -> list[Command]:
    """Commands setting Exqui's protection `protect` (columns unlocked; see
    protection_checks.cells_only)."""
    commands: list[Command] = []
    if sheet.cols.lock is None:
        commands.append(SetLineLocks(sheet, Axis.COL, False, sheet.cols.locks, label))
    return [*commands, SetSheetProtection(sheet, protect, label)]


def set_cell_protection(sheet: Sheet, rng: Ranges, locked: bool) -> Command | None:
    """Lock/unlock rng; whole rows/columns (also beyond the used area) via
    line flags. On an unprotected sheet locking sets LOCK_CELLS; unlocking
    the last locked cell removes it again."""
    label = "Lock Cells" if locked else "Unlock Cells"
    if not isinstance(rng, Range):
        parts = as_ranges(rng)
        if len(parts) != 1:  # each part sees protection set by earlier ones
            return Chain(
                [lambda part=part: set_cell_protection(sheet, part, locked) for part in parts],
                label,
            )
        rng = parts[0]
    commands: list[Command] = []
    current = sheet.protection
    rows, cols = sheet.rows, sheet.cols
    col_default = cols.lock
    if current is None and locked:  # first: it sets the column default
        commands += own_protection(sheet, LOCK_CELLS, label)
        col_default = False if col_default is None else col_default
    full_cols = rng.top == 0 and rng.bottom == MAX_ROWS - 1
    full_rows = rng.left == 0 and rng.right == MAX_COLS - 1
    # line flags (default, overrides) before (after protecting) and after the change
    old_lines = {Axis.ROW: (rows.lock, rows.locks), Axis.COL: (col_default, cols.locks)}
    new_rows, new_cols = (rows.lock, dict(rows.locks)), (col_default, dict(cols.locks))
    cell_flags: dict[tuple[int, int], bool | None] = {}
    if full_cols and full_rows:
        new_rows, new_cols = (None, {}), (locked, {})
        cell_flags = {rc: None for rc, cell in sheet.cells.items() if cell.style.locked is not None}
    elif full_cols or full_rows:
        new = new_cols if full_cols else new_rows
        first, last = (rng.left, rng.right) if full_cols else (rng.top, rng.bottom)
        new[1].update(dict.fromkeys(range(first, last + 1), locked))
        cell_flags = {
            rc: None
            for rc, cell in sheet.cells.items()
            if cell.style.locked is not None and rng.contains(*rc)
        }
        if full_cols:  # row flags win over column flags: crossings get own flags
            for r, row_lock in rows.locks.items():
                if row_lock != locked:
                    cell_flags.update(
                        dict.fromkeys(((r, c) for c in range(first, last + 1)), locked)
                    )
    else:
        cell_flags = dict.fromkeys(style_range(sheet, rng).cells(), locked)
    for axis, (lock, locks) in ((Axis.ROW, new_rows), (Axis.COL, new_cols)):
        if (lock, {i: v for i, v in locks.items() if v != lock}) != old_lines[axis]:
            commands.append(SetLineLocks(sheet, axis, lock, locks, label))
    style_command = _restyle_cells(
        sheet, {rc: {"locked": flag} for rc, flag in cell_flags.items()}, label
    )
    if style_command is not None:
        commands.append(style_command)
    if current == LOCK_CELLS and not locked:
        line_locked = new_rows[0] or new_cols[0] or any(new_rows[1].values())
        line_locked = line_locked or any(new_cols[1].values())
        cells_locked = any(
            cell_flags.get(rc, cell.style.locked) is True for rc, cell in sheet.cells.items()
        )
        if not line_locked and not cells_locked and not any(cell_flags.values()):
            commands.append(SetSheetProtection(sheet, None, label))
    return Transaction(commands, label) if commands else None


def preset_changes(
    rng: Range, preset: str, spec: str | None
) -> dict[tuple[int, int], dict[str, str | bool | None]]:
    """Returns {(row, col): {style field: value}}. A diagonal preset also sets the line of an
    existing diagonal."""
    diagonals = {
        "diagonal-down": ("diagonal_down",),
        "diagonal-up": ("diagonal_up",),
        "diagonal-cross": DIAGONALS,
    }
    out: dict[tuple[int, int], dict[str, str | bool | None]] = {}

    def put(r, c, side, value):
        out.setdefault((r, c), {})[style_key(side)] = value

    for r, c in rng.cells():
        edges = {
            "top": r == rng.top,
            "bottom": r == rng.bottom,
            "left": c == rng.left,
            "right": c == rng.right,
        }
        for side in SIDES:
            if preset == "none":
                put(r, c, side, None)
            elif (
                preset == "all"
                or preset == "outside"
                and edges[side]
                or preset == "inside"
                and not edges[side]
                or (preset == "inside-vertical" and side in ("left", "right") and not edges[side])
                or (preset == "inside-horizontal" and side in ("top", "bottom") and not edges[side])
                or (preset == "vertical" and side in ("left", "right"))
                or (preset == "horizontal" and side in ("top", "bottom"))
                or preset == side
                and edges[side]
            ):
                put(r, c, side, spec)
        if preset == "none":
            out[(r, c)].update(border_diagonal=None, diagonal_down=False, diagonal_up=False)
        elif preset in diagonals:
            out[(r, c)] = {"border_diagonal": spec, **dict.fromkeys(diagonals[preset], True)}
    return out


def apply_borders(sheet: Sheet, rng: Ranges, preset: str, spec: str | None) -> Command | None:
    """Apply a border preset (preset_changes) to each range; toggles: removes
    it where all its edges already have exactly this border."""
    changes: dict = {}
    for part in as_ranges(rng):
        for pos, attrs in preset_changes(style_range(sheet, part), preset, spec).items():
            changes.setdefault(pos, {}).update(attrs)
    if (
        spec is not None
        and changes
        and all(
            getattr(sheet.style(r, c), key) == value
            for (r, c), attrs in changes.items()
            for key, value in attrs.items()
        )
    ):
        changes = {rc: _border_removal(sheet.style(*rc), attrs) for rc, attrs in changes.items()}
    return _restyle_cells(sheet, changes, "Borders")


def _border_removal(style, attrs: dict) -> dict:
    """Changes removing borders set by `attrs`; the shared diagonal line stays
    while the other diagonal is still drawn."""
    out: dict = {key: None for key in attrs if key not in DIAGONALS and key != "border_diagonal"}
    flags = {key: False for key in DIAGONALS if key in attrs}
    if flags:
        out.update(flags)
        if not any(getattr(style, key) for key in DIAGONALS if key not in flags):
            out["border_diagonal"] = None
    return out


def clear_contents(sheet: Sheet, rng: Ranges) -> Command | None:
    """Keeps the style."""
    out = {(r, c): Content("", cell.style) for r, c, cell in _used_cells(sheet, rng) if cell.raw}
    return _set_cells(sheet, out, "Clear")


def value_step(number_format: str) -> float:
    """One displayed unit: a day for dates, an hour for times, 1 % for
    percentages, else 1."""
    plain = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", number_format).lower()
    if is_date_format(number_format):
        return 1.0 if ("y" in plain or "d" in plain) else 1 / 24
    return 0.01 if "%" in plain else 1.0


def step_values(sheet: Sheet, rng: Ranges, steps: int) -> Command | None:
    """Add `steps` units (value_step) to typed numbers; formulas, text and empty
    cells stay. None if no numbers."""
    out = {}
    for r, c, cell in _used_cells(sheet, rng):
        if cell.formula is not None or not is_number(cell.value) or isinstance(cell.value, bool):
            continue
        value = cell.value + steps * value_step(cell.style.number_format)
        # 15 significant digits: no float noise like 0.060000000000000005
        out[(r, c)] = Content(format_general(float(f"{value:.15g}")), cell.style)
    label = "Increase Value" if steps > 0 else "Decrease Value"
    return _set_cells(sheet, out, label)


def clear_style(sheet: Sheet, rng: Ranges) -> Command | None:
    """Reset appearance, keeping the cell type."""
    out = {
        (r, c): Content(cell.raw, cell.style.cleared())
        for r, c, cell in _used_cells(sheet, [style_range(sheet, p) for p in as_ranges(rng)])
        if cell.style != cell.style.cleared()
    }
    return _set_cells(sheet, out, "Clear Style")


def cell_input(
    sheet: Sheet,
    r: int,
    c: int,
    text: str,
    loc: NumberLocale = CANONICAL,
    wb=None,
) -> Command | None:
    """ParseError for a formula invalid or refused by Excel. Fill in omitted
    optional arguments and match to validation spelling; None if unchanged."""
    style = sheet.style(r, c)
    raw, suggested = to_raw(text, style.number_format, loc)
    if is_formula_text(raw):
        sheets = wb.sheets if wb is not None else ()
        charts = frozenset(s.name.casefold() for s in sheets if s.chart is not None)
        node = parse_formula(raw)
        excel_compat.check(node, charts)
        raw = to_formula(defaults.with_defaults(node))
    elif wb is not None:
        raw = validation.list_spelling(wb, sheet, r, c, raw, style.number_format)
    if suggested and style.number_format == "General":
        style = style.with_(number_format=suggested)
    if raw == sheet.raw(r, c) and style == sheet.style(r, c):
        return None
    command = SetCells(sheet, {(r, c): Content(raw, style)}, "Edit Cell")
    if sheet.tables:
        return table_input(sheet, r, c, raw, style, command) or command
    return command


def set_validation(sheet: Sheet, area: Range, rule) -> Command | None:
    """Apply `rule` to area (its own ranges ignored); None removes."""
    rules = validation.apply(sheet.validation, area, rule)
    if rules == sheet.validation:
        return None
    label = "Data Validation" if rule is not None else "Clear Data Validation"
    return SetValidation(sheet, rules, label)


def set_note(sheet: Sheet, r: int, c: int, text: str, author: str = "") -> Command | None:
    """Add, change or delete (empty text) a note; existing ones keep author."""
    old = sheet.notes.get((r, c))
    notes = dict(sheet.notes)
    if not text.strip():
        if old is None:
            return None
        del notes[(r, c)]
        return SetNotes(sheet, notes, "Delete Note")
    note = Note(text, old.author if old is not None else author, old is not None and old.visible)
    if note == old:
        return None
    notes[(r, c)] = note
    return SetNotes(sheet, notes, "Edit Note" if old is not None else "Add Note")


def delete_notes(sheet: Sheet, rng: Ranges) -> Command | None:
    found = positions.inside(sheet.notes, as_ranges(rng))
    if not found:
        return None
    notes = {pos: note for pos, note in sheet.notes.items() if pos not in found}
    return SetNotes(sheet, notes, "Delete Note" if len(found) == 1 else "Delete Notes")


def toggle_note_visible(sheet: Sheet, r: int, c: int) -> Command | None:
    """Toggle a note between always shown and shown on hover."""
    from dataclasses import replace as replaced

    note = sheet.notes.get((r, c))
    if note is None:
        return None
    notes = {**sheet.notes, (r, c): replaced(note, visible=not note.visible)}
    return SetNotes(sheet, notes, "Hide Note" if note.visible else "Show Note")


def set_link(
    sheet: Sheet, r: int, c: int, target: str, text: str = "", tooltip: str = ""
) -> Command | None:
    """`text` replaces the content if given, else an empty cell shows the
    target. Applies hyperlink look."""
    if not target:
        return remove_links(sheet, Range.cell(r, c))
    old = sheet.links.get((r, c))
    links = dict(sheet.links)
    links[(r, c)] = Hyperlink(target, tooltip)
    commands: list[Command] = []
    if links[(r, c)] != old:
        commands.append(SetLinks(sheet, links))
    raw = sheet.raw(r, c)
    if text or not raw:
        # shown as typed, not as a number, date or formula
        raw = literal_raw(text or (target.removeprefix("#")))
    style = with_link_look(sheet.style(r, c), True)
    if raw != sheet.raw(r, c) or style != sheet.style(r, c):
        commands.append(SetCells(sheet, {(r, c): Content(raw, style)}))
    if not commands:
        return None
    return Transaction(commands, "Edit Link" if old is not None else "Add Link")


def remove_links(sheet: Sheet, rng: Ranges) -> Command | None:
    """Text stays, hyperlink look goes."""
    found = positions.inside(sheet.links, as_ranges(rng))
    if not found:
        return None
    links = {pos: link for pos, link in sheet.links.items() if pos not in found}
    commands: list[Command] = [SetLinks(sheet, links)]
    cells = {}
    for pos in found:
        style = with_link_look(sheet.style(*pos), False)
        if style != sheet.style(*pos):
            cells[pos] = Content(sheet.raw(*pos), style)
    if cells:
        commands.append(SetCells(sheet, cells))
    return Transaction(commands, "Remove Link" if len(found) == 1 else "Remove Links")


def pick_item(sheet: Sheet, r: int, c: int, item: validation.Item) -> Command | None:
    """Write a list item; a General cell takes the item's number format."""
    style = sheet.style(r, c)
    if item.number_format and style.number_format == "General":
        style = style.with_(number_format=item.number_format)
    if item.raw == sheet.raw(r, c) and style == sheet.style(r, c):
        return None
    return SetCells(sheet, {(r, c): Content(item.raw, style)}, "Choose Item")


def _typed_content(command: Command, r: int, c: int) -> Content | None:
    """What cell_input's `command` (maybe a Transaction) writes into (r, c)."""
    if isinstance(command, SetCells):
        return command.changes.get((r, c))
    if isinstance(command, Transaction):
        for part in command.commands:
            content = _typed_content(part, r, c)
            if content is not None:
                return content
    return None


def input_violation(wb, sheet: Sheet, r: int, c: int, command: Command):
    """Validation rule violated by cell_input's `command`, or None."""
    content = _typed_content(command, r, c)
    if content is None:
        return None
    return validation.violation(wb, sheet, r, c, content.raw, content.style.number_format)


def autofill(
    sheet: Sheet, source: Range, target: Range, series: bool = True, wb=None
) -> Command | None:
    """series=False copies; with wb, structured refs shift sideways like
    cell refs."""
    columns = tables.column_map(wb) if wb is not None else None
    contents = fill(sheet, source, target, series, columns)
    # merges, links and validation repeat like copies of the source; notes don't
    parts = Parts.of(sheet)
    extras = Extras.of(sheet, source)
    for drow, dcol, area in fill_tiles(source, target):
        paste_parts(parts, extras, drow, dcol, area, notes=False)
    commands = parts.commands(sheet)
    if not contents and not commands:
        return None
    return Transaction([SetCells(sheet, contents), *commands], "Fill")


def fill_tiles(source: Range, target: Range) -> list[tuple[int, int, Range]]:
    """(drow, dcol, area) of source copies covering target outside source,
    both directions, clipped to target."""
    vertical = target.rows != source.rows
    size = source.rows if vertical else source.cols
    out = []
    for direction in (1, -1):
        k = 1
        while True:
            shift = direction * k * size
            tile = source.shifted(shift, 0) if vertical else source.shifted(0, shift)
            area = tile.intersect(target)
            if area is None:
                break
            out.append((shift, 0, area) if vertical else (0, shift, area))
            k += 1
    return out


# ------------------------------------------------------------- structure


def hide_lines(sheet: Sheet, axis: Axis, rng: Ranges, hide: bool) -> Command | None:
    """Hide or show the rows/columns of rng."""
    lines = sheet.lines(axis)
    spans = [axis.span(part) for part in as_ranges(rng)]

    def chosen(i: int) -> bool:
        return any(first <= i <= last for first, last in spans)

    if hide:
        count = len(set().union(*(range(first, last + 1) for first, last in spans)))
        if count + len([i for i in lines.hidden if not chosen(i)]) >= lines.count:
            raise OperationError(_("At least one row and one column must stay visible"))
        new = lines.hidden.union(*(range(first, last + 1) for first, last in spans))
    else:
        new = {i for i in lines.hidden if not chosen(i)}
    if new == lines.hidden:
        return None
    return SetHidden(sheet, axis, new, ("Hide " if hide else "Show ") + axis.plural)


def toggle_merge(sheet: Sheet, sel: Range) -> tuple[Command | None, int]:
    """Merge sel, or unmerge merges in it. Merging keeps only the top-left
    content -> (command, number of values removed)."""
    inside = sheet.merges_in(sel)
    if inside:
        return SetMerges(sheet, [m for m in sheet.merges if m not in inside], "Unmerge Cells"), 0
    if sel.is_cell:
        return None, 0
    cleared = {
        (r, c): Content("", cell.style)
        for r, c, cell in list(sheet.iter_range(sel))
        if (r, c) != (sel.top, sel.left) and cell.raw
    }
    commands: list[Command] = [SetMerges(sheet, sheet.merges + [sel])]
    if cleared:
        commands.insert(0, SetCells(sheet, cleared))
    return Transaction(commands, "Merge Cells"), len(cleared)


def toggle_freeze(sheet: Sheet, active: tuple[int, int]) -> Command:
    """Freeze above/left of the active cell (top row at A1), or unfreeze."""
    if sheet.freeze_rows or sheet.freeze_cols:
        return SetFreeze(sheet, 0, 0, "Unfreeze Panes")
    r, c = active
    return SetFreeze(sheet, 1 if (r, c) == (0, 0) else r, c)


def insert_lines(sheet: Sheet, axis: Axis, sel: Range, after: bool) -> Command:
    """Insert as many lines as sel spans, before or after it."""
    if axis == Axis.ROW and sel.is_full_cols:
        raise OperationError(_("Cannot insert rows for whole columns"))
    if axis == Axis.COL and sel.is_full_rows:
        raise OperationError(_("Cannot insert columns for whole rows"))
    first, last = axis.span(sel)
    return InsertLines(sheet, axis, last + 1 if after else first, last - first + 1)


def delete_lines(sheet: Sheet, axis: Axis, sel: Range) -> Command:
    """Delete the lines sel spans, but never all of them."""
    if axis == Axis.ROW and sel.is_full_cols:
        raise OperationError(_("Cannot delete all rows"))
    if axis == Axis.COL and sel.is_full_rows:
        raise OperationError(_("Cannot delete all columns"))
    first, last = axis.span(sel)
    return DeleteLines(sheet, axis, first, last - first + 1)


# ------------------------------------------------------------------ paste


def _pasted_range(r: int, c: int, rows: int, cols: int) -> Range:
    return Range(r, c, min(MAX_ROWS - 1, r + rows - 1), min(MAX_COLS - 1, c + cols - 1))


def _paste_command(sheet: Sheet, changes: dict) -> Command:
    changes = {pos: v for pos, v in changes.items() if pos[0] < MAX_ROWS and pos[1] < MAX_COLS}
    return Transaction([SetCells(sheet, changes)], "Paste")


def paste_text(
    sheet: Sheet, r: int, c: int, text: str, loc: NumberLocale = CANONICAL
) -> tuple[Command, Range]:
    """Paste external tab-separated text -> (command, pasted range)."""
    lines = parse_tsv(text)
    rows, cols = len(lines), max(len(line) for line in lines)
    changes = {}
    for i, line in enumerate(lines):
        for j, value in enumerate(line):
            style = sheet.style(r + i, c + j)
            try:
                value, suggested = to_raw(value, style.number_format, loc)
            except ParseError:
                value, suggested = "'" + value, None
            if suggested and style.number_format == "General":
                style = style.with_(number_format=suggested)
            changes[(r + i, c + j)] = (
                Content(value, style) if (value or style != DEFAULT_STYLE) else None
            )
    return _paste_command(sheet, changes), _pasted_range(r, c, rows, cols)


def paste_block(sheet: Sheet, r: int, c: int, block: Block) -> tuple[Command, Range]:
    """Paste Exqui cells (formulas shifted) with merges, notes, links and validation."""
    pasted = _pasted_range(r, c, block.rows, block.cols)
    parts = Parts.of(sheet)
    paste_parts(parts, block.extras, r - block.top, c - block.left, pasted)
    cells = {
        pos: v
        for pos, v in block.contents_at(r, c).items()
        if pos[0] < MAX_ROWS and pos[1] < MAX_COLS
    }
    return Transaction([SetCells(sheet, cells), *parts.commands(sheet)], "Paste"), pasted


def move_block(src_sheet: Sheet, src: Range, sheet: Sheet, r: int, c: int) -> tuple[Command, Range]:
    """Move src to (r, c), updating references to it."""
    if r + src.rows > MAX_ROWS or c + src.cols > MAX_COLS:
        raise OperationError(_("Not enough room to paste here"))
    return (
        MoveCells(src_sheet, src, sheet, r, c, "Move Cells"),
        Range(r, c, r + src.rows - 1, c + src.cols - 1),
    )


# ------------------------------------------------------ sort and filter


def guess_header(sheet: Sheet, rng: Range) -> bool:
    """Whether the first row looks like titles: only text/empty, and bold or
    above non-text values (heuristic as in other spreadsheets)."""
    if rng.rows < 2:
        return False
    first = [sheet.cell(rng.top, c) for c in range(rng.left, rng.right + 1)]
    values = [cell.value for cell in first if cell is not None and cell.value not in (None, "")]
    if not values or not all(isinstance(v, str) for v in values):
        return False
    if any(cell is not None and cell.style.bold for cell in first):
        return True
    return any(
        (v := sheet.value(r, c)) is not None and not isinstance(v, str)
        for c in range(rng.left, rng.right + 1)
        for r in range(rng.top + 1, min(rng.bottom, rng.top + 20) + 1)
    )


@dataclass(frozen=True, slots=True)
class SortTarget:
    """Data rows, header row (if any) and the table or AutoFilter that
    remembers the sort."""

    data: Range
    header: int | None
    table: object = None
    autofilter: bool = False


def sort_target(sheet: Sheet, sel: Range, active: tuple[int, int]) -> SortTarget:
    table = tables.table_at(sheet, *active)
    if table is not None:
        return SortTarget(table.data, table.header_row, table)
    af = sheet.autofilter
    if af is not None and af.range.contains(*active):
        return SortTarget(af.data, af.range.top, None, True)
    rng = _target_range(sheet, sel, active)
    if guess_header(sheet, rng):
        return SortTarget(Range(rng.top + 1, rng.left, rng.bottom, rng.right), rng.top)
    return SortTarget(rng, None)


def _target_range(sheet: Sheet, sel: Range, active: tuple[int, int]) -> Range:
    """Selection, or the data around the active cell if only it is selected;
    whole rows/columns clipped to the used area."""
    rng = sel if not sel.is_cell else current_region(sheet, *active)
    if rng.is_full_cols or rng.is_full_rows:
        rng = clip_to_used(sheet, rng)
    return rng


def _change_filter(sheet: Sheet, table, **changes) -> Command:
    """table None: the sheet's AutoFilter."""
    if table is not None:
        return SetTables(sheet, with_table(sheet, table, replace(table, **changes)))
    return SetAutoFilter(sheet, replace(sheet.autofilter, **changes))


def _remember_sort(sheet: Sheet, target: SortTarget, keys) -> list[Command]:
    """Store a single-key sort in the table or AutoFilter (shows sort arrow)."""
    sort = (keys[0].column - target.data.left, keys[0].descending) if len(keys) == 1 else None
    if target.table is not None and target.table.sort != sort:
        return [_change_filter(sheet, target.table, sort=sort)]
    if target.autofilter and sheet.autofilter.sort != sort:
        return [_change_filter(sheet, None, sort=sort)]
    return []


def sort(
    sheet: Sheet, target: SortTarget, keys: list, case_sensitive: bool = False
) -> Command | None:
    """keys: sorting.SortKey, most important first. Reapplies filters."""
    data = target.data
    if data.rows < 2 or not keys:
        return None
    if sheet.merges_in(data):
        raise OperationError(_("Ranges with merged cells cannot be sorted"))
    if any(data.contains(*pos) for pos in sheet.spilled) or any(
        spill.area.intersect(data) is not None for spill in sheet.spills.values()
    ):
        # spilled values belong to their formula and cannot move
        raise OperationError(
            _("Ranges with spilled values cannot be sorted – sort the formula's result with SORT()")
        )
    commands: list[Command] = []
    result = sorting.sort_rows(sheet, data, keys, case_sensitive)
    if result is not None:
        commands.append(SetCells(sheet, result.cells, "Sort"))
        if result.notes is not None:
            commands.append(SetNotes(sheet, result.notes, "Sort"))
        if result.links is not None:
            commands.append(SetLinks(sheet, result.links, "Sort"))
    commands += _remember_sort(sheet, target, keys)
    if not commands:
        return None
    if any(area.criteria for area in filters.areas(sheet)):
        commands.append(ReapplyFilters(sheet, "Sort"))
    return Transaction(commands, "Sort")


def toggle_filter(sheet: Sheet, sel: Range, active: tuple[int, int]) -> tuple[Command, bool]:
    """Toggle filter buttons for the table or range at the active cell
    -> (command, whether buttons are shown)."""
    table = tables.table_at(sheet, *active)
    if table is not None:
        on = not table.filter_buttons
        new = replace(
            table,
            filter_buttons=on,
            criteria=table.criteria if on else (),
            sort=table.sort if on else None,
        )
        commands: list[Command] = [SetTables(sheet, with_table(sheet, table, new), "Filter")]
        if table.criteria and not on:
            commands.append(ReapplyFilters(sheet))
        return Transaction(commands, "Filter"), on
    if sheet.autofilter is not None:
        commands = [SetAutoFilter(sheet, None, "Remove Filter")]
        if sheet.autofilter.criteria:
            commands.append(ReapplyFilters(sheet, "Remove Filter"))
        return Transaction(commands, "Remove Filter"), False
    rng = _target_range(sheet, sel, active)
    if rng.rows < 2:
        rng = Range(rng.top, rng.left, rng.top + 1, rng.right)
    return SetAutoFilter(sheet, AutoFilter(rng), "Filter"), True


def set_criterion(sheet: Sheet, area, column: int, criterion) -> Command | None:
    """criterion None: show all rows."""
    criteria = tuple(c for c in area.criteria if c.column != column)
    if criterion is not None:
        criteria += (replace(criterion, column=column),)
    return _set_criteria(sheet, area, criteria)


def set_checked_values(sheet: Sheet, area, column: int, checked: set[str]) -> Command | None:
    """Show the rows with the values `checked` (casefolded) of a column, hide its others."""
    return _set_criteria(sheet, area, filters.criteria_for_checked(sheet, area, column, checked))


def _set_criteria(sheet: Sheet, area, criteria: tuple) -> Command | None:
    if criteria == area.criteria:
        return None
    change = _change_filter(sheet, area.table, criteria=criteria)
    return Transaction([change, ReapplyFilters(sheet)], "Filter")


def clear_filters(sheet: Sheet) -> Command | None:
    """Remove all filter criteria of the sheet."""
    commands: list[Command] = []
    # one list: each SetTables replaces all tables of the sheet
    cleared = [replace(t, criteria=()) if t.criteria else t for t in sheet.tables]
    if cleared != sheet.tables:
        commands.append(SetTables(sheet, cleared))
    if sheet.autofilter is not None and sheet.autofilter.criteria:
        commands.append(_change_filter(sheet, None, criteria=()))
    if not commands and not sheet.rows.filtered:
        return None
    commands.append(ReapplyFilters(sheet))
    return Transaction(commands, "Clear Filters")


def reapply_filters(sheet: Sheet) -> Command:
    return ReapplyFilters(sheet, "Reapply Filters")
