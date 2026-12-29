# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Workbook: sheets, defined names and the low-level mutations of the model.

The mutators (set_cell, insert_lines, ...) neither record undo information
nor recalculate: they note what changed in `changes`. Undoable changes: use
commands via Document.execute().
"""

from collections.abc import Callable
from dataclasses import dataclass, field, replace

from ..base.address import Axis, Range
from ..base.values import PARSE
from ..formula import ParseError, parse_formula, refshift, to_formula
from ..text.formatting import parse_input
from ..util.naming import unique_name
from . import positions
from . import tables as table_rules
from .external_book import ExternalBook
from .names import DefinedName, has_relative, shift_relative_name
from .positions import PositionBinding
from .protection import WorkbookProtection
from .sheet import DEFAULT_STYLE, Cell, Content, Sheet, Style

Key = tuple[Sheet, int, int]


@dataclass(slots=True)
class Changes:
    """What the mutators changed since last taken."""

    # cells whose content changed: they and their dependents recalculate
    pending: set[Key] = field(default_factory=set)
    # cells that only need redrawing
    touched: set[Key] = field(default_factory=set)
    # formula cells to register (again) with the calculation engine
    formulas: set[Key] = field(default_factory=set)
    # casefolded defined names whose users register again
    names: set[str] = field(default_factory=set)
    # sheets whose hidden or filtered rows changed: SUBTOTAL recalculates
    hidden_rows: set[Sheet] = field(default_factory=set)
    # sizes, hidden lines, merges, freeze, names, ... changed: re-measure,
    # no formula needs re-evaluating
    layout: bool = False
    # cells moved or sheets changed: re-register and recalculate every formula
    rebuild: bool = False


def _without_filters(tables) -> list:
    """Tables as formulas see them."""
    return [replace(table, criteria=(), sort=None) for table in tables]


class Workbook:
    _PARSE = object()  # marker: let load_cell parse the raw text

    def __init__(self, bindings: tuple[PositionBinding, ...] = ()):
        self.sheets: list[Sheet] = []
        self.names: dict[str, DefinedName] = {}  # key: casefolded name
        # set while the structure is protected
        self.protection: WorkbookProtection | None = None
        # linked workbooks, by casefolded file name
        self.external: dict[str, ExternalBook] = {}
        # position-bound sheet attributes kept in sync with cell positions
        self.bindings = bindings
        self.changes = Changes()

    @classmethod
    def new(cls, bindings: tuple[PositionBinding, ...] = ()) -> Workbook:
        wb = cls(bindings)
        wb.insert_sheet(Sheet("Sheet1"), 0)
        return wb

    # ----------------------------------------------------- queries

    def sheet_by_name(self, name: str) -> Sheet | None:
        folded = name.casefold()
        for s in self.sheets:
            if s.name.casefold() == folded:
                return s
        return None

    def sheet_by_id(self, sheet_id: str) -> Sheet | None:
        return next((s for s in self.sheets if s.id == sheet_id), None)

    def unique_sheet_name(self, base: str = "Sheet") -> str:
        return unique_name(
            base, lambda name: self.sheet_by_name(name) is not None, len(self.sheets) + 1
        )

    def sheet_name_problem(self, name: str, sheet: Sheet | None = None) -> str | None:
        """User message why `name` is invalid for `sheet` (None: new sheet); None if valid."""
        if not name.strip():
            return _("Sheet names cannot be empty")
        if any(ch in name for ch in "[]*?/\\:") or len(name) > 31:
            return _("Sheet names cannot contain [ ] * ? / \\ : and must be at most 31 characters")
        other = self.sheet_by_name(name)
        if other is not None and other is not sheet:
            return _("A sheet named “{name}” already exists").format(name=name)
        return None

    def visible_sheets(self) -> list[Sheet]:
        return [s for s in self.sheets if not s.hidden]

    def ensure_visible_sheet(self) -> None:
        """Unhide the first sheet if all are hidden (damaged files)."""
        if self.sheets and not self.visible_sheets():
            self.sheets[0].hidden = False

    # ---------------------------------------------- cell mutations

    def _load(self, cell: Cell, sheet: Sheet | None = None, row: int = 0, col: int = 0) -> None:
        parsed = parse_input(cell.raw, cell.style.number_format)
        cell.formula = None
        if parsed.kind == "formula":
            try:
                cell.formula = parse_formula(cell.raw)
                if sheet is not None and "[" in cell.raw:
                    cell.formula = table_rules.bind(cell.formula, sheet, row, col)
                cell.value = None
            except ParseError:
                cell.value = PARSE if cell.fallback is None else cell.fallback
        else:
            cell.value = parsed.value

    def set_cell(
        self,
        sheet: Sheet,
        row: int,
        col: int,
        raw: str,
        style: Style = DEFAULT_STYLE,
        fallback=None,
    ) -> None:
        """`fallback`: imported value shown for formulas Exqui cannot calculate."""
        key = (sheet, row, col)
        old = sheet.cells.get((row, col))
        changes = self.changes
        changes.touched.add(key)
        if sheet.spills or sheet.blocked_spills:
            self._spill_touch(sheet, row, col, raw)
        if raw == "" and style == DEFAULT_STYLE:
            if old is None:
                return
            del sheet.cells[(row, col)]
            sheet.invalidate_extent()
            changes.formulas.add(key)
            if old.raw:
                changes.pending.add(key)
            return
        if old is not None and old.raw == raw and (fallback is None or fallback == old.fallback):
            if old.style != style:
                old.style = style
                if old.formula is None:
                    before = old.value
                    self._load(old, sheet, row, col)
                    if old.value != before or type(old.value) is not type(before):
                        changes.pending.add(key)
            return
        cell = Cell(raw, style, fallback=fallback)
        self._load(cell, sheet, row, col)
        if old is None:
            sheet.invalidate_extent()
        sheet.cells[(row, col)] = cell
        changes.formulas.add(key)
        changes.pending.add(key)

    def _spill_touch(self, sheet: Sheet, row: int, col: int, raw: str) -> None:
        """Spills covering the cell re-check their area; a cell losing its
        formula frees its spill area."""
        for anchor, area in [(a, s.area) for a, s in sheet.spills.items()] + list(
            sheet.blocked_spills.items()
        ):
            if anchor != (row, col) and area.contains(row, col):
                self.changes.pending.add((sheet, *anchor))
        if not raw.startswith("="):
            sheet.blocked_spills.pop((row, col), None)
            self.changes.pending |= {(sheet, *p) for p in sheet.drop_spill(row, col)}

    def load_cell(
        self,
        sheet: Sheet,
        row: int,
        col: int,
        raw: str,
        style: Style = DEFAULT_STYLE,
        value=_PARSE,
        formula=None,
        fallback=None,
    ) -> None:
        """Fast path for a known value or parsed formula. Needs the rebuild of
        the next flush() to register dependencies."""
        if formula is not None and sheet.tables and "[" in raw:
            bound = table_rules.bind(formula, sheet, row, col)
            if bound != formula:  # store it as shown: [@Price] inside the table
                formula, raw = bound, to_formula(bound)
        cell = Cell(raw, style, formula, None, fallback)
        if formula is not None:
            cell.value = fallback
        elif value is Workbook._PARSE:
            self._load(cell, sheet, row, col)
        else:
            cell.value = value
        sheet.cells[(row, col)] = cell
        sheet.invalidate_extent()
        self.changes.rebuild = True

    # ------------------------------------------------------ sheets

    def insert_sheet(self, sheet: Sheet, index: int) -> None:
        self.sheets.insert(index, sheet)
        self.changes.rebuild = True

    def remove_sheet(self, sheet: Sheet):
        """Returns (index, rewritten formulas, rewritten names). Adjusts 3D
        references ending at the sheet."""
        index = self.sheets.index(sheet)
        order = [s.name for s in self.sheets]
        del self.sheets[index]
        rewritten, names_old = self._rewrite_formulas(
            lambda t, _fs: refshift.drop_sheet(t, sheet.name, order), coordinates_too=True
        )
        names_old = {k: v for k, v in names_old.items() if k[0] is not sheet}
        self.changes.rebuild = True
        return index, rewritten, names_old

    def move_sheet(self, sheet: Sheet, index: int) -> int:
        old = self.sheets.index(sheet)
        del self.sheets[old]
        self.sheets.insert(index, sheet)
        self.changes.rebuild = True
        return old

    def rename_sheet(self, sheet: Sheet, name: str) -> str:
        old = sheet.name
        self._rewrite_formulas(
            lambda t, _fs: refshift.rename_sheet(t, old, name), coordinates_too=True
        )
        sheet.name = name
        self.changes.rebuild = True
        return old

    # ------------------------------------------- formula rewriting

    def _rewrite_formulas(
        self,
        shift,
        skip_check: Callable[[Key], bool] | None = None,
        coordinates_too: bool = False,
    ) -> tuple[dict[Key, str], dict[tuple, DefinedName]]:
        """Apply shift(tree, formula_sheet_name) to all formulas and names
        (workbook names: sheet ''), except where skip_check(key). Relative parts
        of names shift only if coordinates_too (shifts not moving coordinates).
        No re-registering: rebuild or _reregister_users() after.

        Returns ({key: old raw} at pre-move positions, {name key: old DefinedName}).
        """
        rewritten: dict[Key, str] = {}
        for s in self.sheets:
            for (r, c), cell in s.cells.items():
                if cell.formula is None or (skip_check is not None and skip_check((s, r, c))):
                    continue
                tree = shift(cell.formula, s.name)
                if tree != cell.formula:
                    rewritten[(s, r, c)] = cell.raw
                    cell.formula = tree
                    cell.raw = to_formula(tree)
        # rule/chart/link formulas (undo: commands snapshot them)
        for s in self.sheets:
            for binding in self.bindings:
                value = getattr(s, binding.attr)
                if binding.rewrite is not None and value:
                    setattr(
                        s,
                        binding.attr,
                        binding.rewrite(value, lambda t, name=s.name: shift(t, name)),
                    )
        names_old: dict[tuple, DefinedName] = {}
        for scope in [None, *self.sheets]:
            container = self._names_of(scope)
            for key, defined in list(container.items()):
                home = "" if scope is None else scope.name
                if not coordinates_too and has_relative(defined.target):
                    # relative parts are stored relative to A1: only shift absolute ones
                    target = shift_relative_name(defined.target, lambda t, h=home: shift(t, h))
                else:
                    target = shift(defined.target, home)
                if target != defined.target:
                    names_old[(scope, key)] = defined
                    container[key] = replace(defined, target=target)
        return rewritten, names_old

    def _names_of(self, scope: Sheet | None) -> dict:
        return self.names if scope is None else scope.names

    def _hidden_on(self, name: str, scope: Sheet | None) -> set[str]:
        """Casefolded names of sheets where a local name hides workbook name
        `name` (empty for sheet scope)."""
        if scope is not None:
            return set()
        return {s.name.casefold() for s in self.sheets if name.casefold() in s.names}

    def _reregister_users(self, rewritten, *spellings: str) -> None:
        """Re-register rewritten formulas and all using one of the spellings
        (e.g. a new name that gave #NAME? so far)."""
        self.changes.formulas |= set(rewritten)
        self.changes.pending |= set(rewritten)
        self.changes.names |= {spelling.casefold() for spelling in spellings}
        self.changes.layout = True

    # -------------------------------------------- rows and columns

    def set_size(self, sheet: Sheet, axis: Axis, index: int, size: int | None) -> int | None:
        lines = sheet.lines(axis)
        old = lines.sizes.get(index)
        lines.set_size(index, size)
        self.changes.layout = True
        return old

    def set_hidden_lines(self, sheet: Sheet, axis: Axis, hidden) -> set[int]:
        """Returns the old set."""
        old = sheet.lines(axis).set_hidden(hidden)
        if axis == Axis.ROW:
            self.changes.hidden_rows.add(sheet)
        self.changes.layout = True
        return old

    def set_line_locks(self, sheet: Sheet, axis: Axis, lock, locks: dict) -> tuple:
        """Replace the lock flags of rows or columns; returns the old (lock, locks)."""
        old = sheet.lines(axis).set_locks(lock, locks)
        self.changes.layout = True
        return old

    def set_filtered(self, sheet: Sheet, rows) -> set[int]:
        """Replace the filter-hidden rows; returns the old set."""
        old = sheet.rows.set_filtered(rows)
        self.changes.hidden_rows.add(sheet)
        self.changes.layout = True
        return old

    def set_freeze(self, sheet: Sheet, rows: int, cols: int) -> tuple[int, int]:
        """Returns the old (rows, cols)."""
        old = (sheet.freeze_rows, sheet.freeze_cols)
        sheet.freeze_rows, sheet.freeze_cols = rows, cols
        self.changes.layout = True
        return old

    def insert_lines(self, sheet: Sheet, axis: Axis, index: int, count: int):
        """Returns (rewritten formulas, rewritten names, table cells): the
        {(row, col): Content} new table lines need (headers, calculated
        formulas), not yet set."""
        rewritten, names_old = self._rewrite_formulas(
            lambda t, fs: refshift.insert_lines(t, fs, sheet.name, axis, index, count)
        )
        sheet.cells = positions.insert_lines(sheet.cells, axis, index, count)
        sheet.lines(axis).insert(index, count)
        for binding in self.bindings:
            if binding.insert is not None:
                value = binding.insert(getattr(sheet, binding.attr), axis, index, count)
                setattr(sheet, binding.attr, value)
        table_cells = self._insert_into_tables(sheet, axis, index, count) if sheet.tables else {}
        freeze = sheet.freeze_along(axis)
        if index < freeze:
            sheet.set_freeze_along(axis, min(axis.limit - 1, freeze + count))
        sheet.invalidate_extent()
        self.changes.rebuild = True
        return rewritten, names_old, table_cells

    def delete_lines(self, sheet: Sheet, axis: Axis, index: int, count: int):
        """Returns (removed contents, removed sizes, rewritten formulas,
        rewritten names, old freeze (rows, cols))."""
        end = index + count
        removed: dict[tuple[int, int], Content] = {}
        for r, c in sheet.cells:
            if index <= axis.pick(r, c) < end:
                removed[(r, c)] = sheet.content(r, c)
        rewritten, names_old = self._rewrite_formulas(
            lambda t, fs: refshift.delete_lines(t, fs, sheet.name, axis, index, count)
        )
        for r, c in removed:
            rewritten.pop((sheet, r, c), None)
        sheet.cells = positions.delete_lines(sheet.cells, axis, index, count)
        sizes = sheet.lines(axis).delete(index, count)
        for binding in self.bindings:
            setattr(
                sheet,
                binding.attr,
                binding.delete(getattr(sheet, binding.attr), axis, index, count),
            )
        old_freeze = (sheet.freeze_rows, sheet.freeze_cols)
        freeze = sheet.freeze_along(axis)
        sheet.set_freeze_along(axis, freeze - max(0, min(end, freeze) - index))
        sheet.invalidate_extent()
        self.changes.rebuild = True
        return removed, sizes, rewritten, names_old, old_freeze

    def _insert_into_tables(self, sheet: Sheet, axis: Axis, index: int, count: int) -> dict:
        """Move/grow tables. Returns contents for new lines: column headers,
        calculated column formulas."""
        before = {t.name: t for t in sheet.tables}
        sheet.tables, headers = table_rules.insert_lines(sheet.tables, axis, index, count)
        cells: dict[tuple[int, int], Content] = {}

        def style_at(r: int, c: int) -> Style:
            """Also sees cells set earlier in this loop."""
            return cells[(r, c)].style if (r, c) in cells else sheet.style(r, c)

        for table in sheet.tables:
            for r, c, text in headers.get(table.name, ()):
                style = style_at(r, c - 1) if c > table.range.left else style_at(r, c + 1)
                cells[(r, c)] = Content(text, style)
            old = before.get(table.name)
            if axis != Axis.ROW or old is None or old.range.rows == table.range.rows:
                continue
            data = table.data
            for r in range(index, index + count):
                if not data.top <= r <= data.bottom:
                    continue
                for j, column in enumerate(table.columns):
                    raw = table_rules.calculated_formula(column, r - data.top)
                    if raw is not None:
                        c = table.range.left + j
                        cells[(r, c)] = Content(raw, style_at(r - 1, c))
        return cells

    # ----------------------------- sheet attributes and protection

    def set_sheet_attr(self, sheet: Sheet, attr: str, value):
        """Replace a sheet attribute; returns the old value."""
        old = getattr(sheet, attr)
        setattr(sheet, attr, value)
        if attr == "merges":  # merges block spill areas
            self.changes.pending |= {(sheet, *a) for a in [*sheet.spills, *sheet.blocked_spills]}
        if attr == "tables" and _without_filters(old) != _without_filters(value):
            self.changes.rebuild = True  # structured references may move
        else:
            self.changes.layout = True
        return old

    def set_external(self, external: dict[str, ExternalBook]) -> dict[str, ExternalBook]:
        """Replace the linked workbooks (paths and values); returns the old ones."""
        old = self.external
        self.external = external
        self.changes.rebuild = True
        return old

    def set_workbook_protection(self, protection):
        """`protection`: WorkbookProtection or None; returns the old one."""
        old = self.protection
        self.protection = protection
        self.changes.layout = True
        return old

    # ------------------------------------------------------ tables

    def rename_table(self, old: str, new: str) -> dict[Key, str]:
        """Also renames uses in formulas; returns their old text."""
        sheet, table = table_rules.find(self, old)
        sheet.tables = [replace(t, name=new) if t is table else t for t in sheet.tables]
        rewritten, _ = self._rewrite_formulas(
            lambda t, _fs: table_rules.rename_table(t, old, new), coordinates_too=True
        )
        self.changes.rebuild = True
        return rewritten

    def rename_table_column(self, table_name: str, old: str, new: str) -> dict[Key, str]:
        """Also renames uses in formulas; returns their old text."""
        sheet, table = table_rules.find(self, table_name)
        i = table.column_index(old)
        columns = list(table.columns)
        columns[i] = replace(columns[i], name=new)
        sheet.tables = [
            replace(t, columns=tuple(columns)) if t is table else t for t in sheet.tables
        ]
        rewritten, _ = self._rewrite_formulas(
            lambda t, _fs: table_rules.rename_column(t, table.name, old, new),
            coordinates_too=True,
        )
        # formulas that already used the new name (#NAME? so far) change too
        self._reregister_users(rewritten, old, new)
        return rewritten

    # ------------------------------------------------ moving cells

    def move_cells(self, src_sheet: Sheet, src: Range, dst_sheet: Sheet, drow: int, dcol: int):
        """Move a block of cells, rewriting references to it.

        Returns (old src contents, old dst contents (None: was empty),
        rewritten formulas elsewhere, rewritten names).
        """
        dst = src.shifted(drow, dcol)
        moving = {pos: cell for pos, cell in src_sheet.cells.items() if src.contains(*pos)}
        old_src = {pos: src_sheet.content(*pos) for pos in moving}
        old_dst: dict[tuple[int, int], Content | None] = {
            pos: dst_sheet.content(*pos) for pos in dst_sheet.cells if dst.contains(*pos)
        }
        for r, c in moving:
            old_dst.setdefault((r + drow, c + dcol), None)

        def moving_formula(tree):
            src_name, dst_name = src_sheet.name, dst_sheet.name
            return refshift.move_refs(tree, src_name, dst_name, src_name, src, dst_name, drow, dcol)

        for cell in moving.values():
            if cell.formula is not None:
                tree = moving_formula(cell.formula)
                if tree != cell.formula:
                    cell.formula = tree
                    cell.raw = to_formula(tree)

        # items carried with the cells leave the source before the formulas
        # elsewhere are rewritten; theirs are rewritten like the moved cells'
        carried = {}
        for binding in self.bindings:
            if binding.take is not None:
                rest, carried[binding] = binding.take(
                    getattr(src_sheet, binding.attr), src, moving_formula
                )
                setattr(src_sheet, binding.attr, rest)

        # formulas staying in place (excluding moved and overwritten ones) and names
        def skip_check(key: Key) -> bool:
            s, r, c = key
            return (s is src_sheet and (r, c) in moving) or (s is dst_sheet and dst.contains(r, c))

        rewritten, names_old = self._rewrite_formulas(
            lambda tree, formula_sheet: refshift.move_refs(
                tree, formula_sheet, formula_sheet, src_sheet.name, src, dst_sheet.name, drow, dcol
            ),
            skip_check,
        )

        src_sheet.cells, dst_sheet.cells = positions.move(
            src_sheet.cells, src, dst_sheet.cells, drow, dcol, src_sheet is dst_sheet
        )
        for binding, items in carried.items():
            setattr(
                dst_sheet,
                binding.attr,
                binding.put(getattr(dst_sheet, binding.attr), dst, items, drow, dcol),
            )
        for binding in self.bindings:
            if binding.move is not None:
                a, b = binding.move(
                    getattr(src_sheet, binding.attr),
                    src,
                    getattr(dst_sheet, binding.attr),
                    drow,
                    dcol,
                    src_sheet is dst_sheet,
                )
                setattr(src_sheet, binding.attr, a)
                setattr(dst_sheet, binding.attr, b)
        src_sheet.invalidate_extent()
        dst_sheet.invalidate_extent()
        self.changes.rebuild = True
        return old_src, old_dst, rewritten, names_old

    # ------------------------------------------------------- names

    def define_name(
        self,
        name: str,
        target,
        scope: Sheet | None = None,
        hidden: bool = False,
        comment: str = "",
    ) -> DefinedName | None:
        """Define or delete (target None) a name of the workbook or sheet
        `scope`; returns the old one."""
        container = self._names_of(scope)
        key = name.casefold()
        old = container.pop(key, None)
        if target is not None:
            container[key] = DefinedName(name, target, hidden, comment)
        # re-register every formula seeing this spelling
        self.changes.names.add(key)
        self.changes.layout = True
        return old

    def rename_name(self, old: str, new: str, scope: Sheet | None = None) -> dict[Key, str]:
        """Also renames uses in formulas that see this name (a workbook name
        is not seen where a local name hides it)."""
        container = self._names_of(scope)
        defined = container.pop(old.casefold())
        container[new.casefold()] = replace(defined, name=new)
        hidden_on = self._hidden_on(old, scope)
        rewritten, _ = self._rewrite_formulas(
            lambda t, fs: refshift.rename_name(
                t, old, new, None if scope is None else scope.name, fs, hidden_on
            ),
            coordinates_too=True,
        )
        # formulas that already used the new name (#NAME? so far) change too
        self._reregister_users(rewritten, old, new)
        return rewritten

    def move_name_scope(
        self, name: str, old_scope: Sheet | None, new_scope: Sheet | None
    ) -> dict[Key, str]:
        """Scope None: workbook. Formulas using it are rewritten to keep finding it."""
        defined = self._names_of(old_scope).pop(name.casefold())
        self._names_of(new_scope)[name.casefold()] = defined
        hidden_on = self._hidden_on(name, old_scope)
        rewritten, _ = self._rewrite_formulas(
            lambda t, fs: refshift.rescope_name(
                t,
                name,
                None if old_scope is None else old_scope.name,
                None if new_scope is None else new_scope.name,
                fs,
                hidden_on,
            ),
            coordinates_too=True,
        )
        self._reregister_users(rewritten, name)
        return rewritten
