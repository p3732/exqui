"""Workbook: sheets, low-level mutations, recalculation and change notification.

The low-level mutators (set_cell, insert_lines, ...) do not record undo
information themselves; use commands via Workbook.execute() for that.
"""

from dataclasses import dataclass, field, replace
from typing import Callable

from gi.repository import GObject

from ..calc import CalcEngine, Key
from ..editing.commands import Command, UndoStack
from ..features import tables as table_rules
from ..features import validation
from ..features.names import DefinedName, has_relative, shift_relative_name
from ..formula import ParseError, parse_formula, refshift, to_formula
from ..positioning import positions
from ..positioning.positioned import PARTS
from ..presentation.formatting import parse_input
from .address import Axis, Range
from .sheet import DEFAULT_STYLE, Cell, Content, Sheet, Style
from .values import PARSE


@dataclass(slots=True)
class ChangeSet:
    cells: set[Key] = field(default_factory=set)
    # sheets, names, row/col sizes, positions or other layout changed
    structure: bool = False


class Workbook(GObject.Object):
    """Signal "changed" (ChangeSet) after each flush: what listeners must
    redraw or re-measure."""

    __gtype_name__ = "ExquiWorkbook"
    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, (object,))}

    _PARSE = object()  # marker: let load_cell parse the raw text

    def __init__(self):
        super().__init__()
        self.sheets: list[Sheet] = []
        self.names: dict[str, DefinedName] = {}  # key: casefolded name
        # core.protection.WorkbookProtection while the structure is protected
        self.protection = None
        # linked workbooks {casefolded file name: core.external.ExternalBook}
        self.external: dict = {}
        self.calc = CalcEngine(self)
        self.history = UndoStack()
        self._pending: set[Key] = set()
        self._touched: set[Key] = set()
        # _layout: sizes, hidden lines, merges, freeze, names, ... changed;
        #   listeners must re-measure, no formula needs re-evaluating.
        # _rebuild: cells moved or sheets changed; the dependency graph is
        #   rebuilt and every formula recalculated.
        self._layout = False
        self._rebuild = False

    @classmethod
    def new(cls) -> Workbook:
        wb = cls()
        wb.insert_sheet(Sheet("Sheet1"), 0)
        wb.flush()
        wb.history.clear()
        return wb

    # ----------------------------------------------------- queries

    def sheet_by_name(self, name: str) -> Sheet | None:
        folded = name.casefold()
        for s in self.sheets:
            if s.name.casefold() == folded:
                return s
        return None

    def unique_sheet_name(self, base: str = "Sheet") -> str:
        i = len(self.sheets) + 1
        while self.sheet_by_name(f"{base}{i}") is not None:
            i += 1
        return f"{base}{i}"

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
        self._touched.add(key)
        if sheet.spills or sheet.blocked_spills:
            self._spill_touch(sheet, row, col, raw)
        if raw == "" and style == DEFAULT_STYLE:
            if old is None:
                return
            del sheet.cells[(row, col)]
            sheet.invalidate_extent()
            self.calc.unregister(key)
            if old.raw:
                self._pending.add(key)
            return
        if old is not None and old.raw == raw and (fallback is None or fallback == old.fallback):
            if old.style != style:
                old.style = style
                if old.formula is None:
                    before = old.value
                    self._load(old, sheet, row, col)
                    if old.value != before or type(old.value) is not type(before):
                        self._pending.add(key)
            return
        cell = Cell(raw, style, fallback=fallback)
        self._load(cell, sheet, row, col)
        if old is None:
            sheet.invalidate_extent()
        sheet.cells[(row, col)] = cell
        self.calc.register(key, cell.formula)
        self._pending.add(key)

    def _spill_touch(self, sheet: Sheet, row: int, col: int, raw: str) -> None:
        """Spills covering the cell re-check their area; a cell losing its
        formula frees its spill area."""
        for anchor, area in [(a, s.area) for a, s in sheet.spills.items()] + list(
            sheet.blocked_spills.items()
        ):
            if anchor != (row, col) and area.contains(row, col):
                self._pending.add((sheet, *anchor))
        if not raw.startswith("="):
            sheet.blocked_spills.pop((row, col), None)
            self._pending |= self.calc.drop_spill(sheet, row, col)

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
        """Fast path for a known value or parsed formula. Dependencies are
        registered by the rebuild in the next flush() (required)."""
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
        self._rebuild = True

    # ------------------------------------------------------ sheets

    def insert_sheet(self, sheet: Sheet, index: int) -> None:
        self.sheets.insert(index, sheet)
        self._rebuild = True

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
        self._rebuild = True
        return index, rewritten, names_old

    def move_sheet(self, sheet: Sheet, index: int) -> int:
        old = self.sheets.index(sheet)
        del self.sheets[old]
        self.sheets.insert(index, sheet)
        self._rebuild = True
        return old

    def rename_sheet(self, sheet: Sheet, name: str) -> str:
        old = sheet.name
        self._rewrite_formulas(
            lambda t, _fs: refshift.rename_sheet(t, old, name), coordinates_too=True
        )
        sheet.name = name
        self._rebuild = True
        return old

    # ------------------------------------------- formula rewriting

    def _rewrite_formulas(
        self,
        shift,
        skip_check: Callable[[Key], bool] | None = None,
        coordinates_too: bool = False,
    ) -> tuple[dict[Key, str], dict[tuple, DefinedName]]:
        """Apply shift(tree, formula_sheet_name) to all formulas and names
        (workbook names get '' as sheet). Skips formulas where skip_check(key);
        relative parts of names are only shifted if coordinates_too (shifts
        that do not move coordinates).

        Does not re-register dependencies: rebuild or _reregister() after.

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
            for part in PARTS:
                value = getattr(s, part.attr)
                if part.rewrite is not None and value:
                    setattr(
                        s, part.attr, part.rewrite(value, lambda t, name=s.name: shift(t, name))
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
        """Defined names of a sheet, or of the workbook for scope None."""
        return self.names if scope is None else scope.names

    def _hidden_on(self, name: str, scope: Sheet | None) -> set[str]:
        """Casefolded names of the sheets where a local name hides workbook
        name `name` (empty for sheet names)."""
        if scope is not None:
            return set()
        return {s.name.casefold() for s in self.sheets if name.casefold() in s.names}

    def _reregister_users(self, rewritten, *spellings: str) -> None:
        """Re-register rewritten formulas and every formula using one of the
        spellings (e.g. a new name that gave #NAME? so far)."""
        users = set(rewritten)
        for spelling in spellings:
            users |= self.calc.name_users(spelling.casefold())
        self._reregister(users)
        self._layout = True

    def _reregister(self, keys) -> None:
        """Re-register formulas changed in place and queue them (no full rebuild)."""
        for key in keys:
            sheet, r, c = key
            cell = sheet.cells.get((r, c))
            if cell is not None:
                self.calc.register(key, cell.formula)
                self._pending.add(key)

    # -------------------------------------------- rows and columns

    def set_size(self, sheet: Sheet, axis: Axis, index: int, size: int | None) -> int | None:
        lines = sheet.lines(axis)
        old = lines.sizes.get(index)
        lines.set_size(index, size)
        self._layout = True
        return old

    def set_hidden_lines(self, sheet: Sheet, axis: Axis, hidden) -> set[int]:
        """Returns the old set."""
        old = sheet.lines(axis).set_hidden(hidden)
        self._layout = True
        return old

    def set_line_locks(self, sheet: Sheet, axis: Axis, lock, locks: dict) -> tuple:
        """Replace the lock flags of rows or columns; returns the old (lock, locks)."""
        old = sheet.lines(axis).set_locks(lock, locks)
        self._layout = True
        return old

    def set_filtered(self, sheet: Sheet, rows) -> set[int]:
        """Replace the filter-hidden rows; returns the old set."""
        old = sheet.rows.set_filtered(rows)
        self._layout = True
        return old

    def set_freeze(self, sheet: Sheet, rows: int, cols: int) -> tuple[int, int]:
        """Returns the old (rows, cols)."""
        old = (sheet.freeze_rows, sheet.freeze_cols)
        sheet.freeze_rows, sheet.freeze_cols = rows, cols
        self._layout = True
        return old

    @staticmethod
    def _freeze_along(sheet: Sheet, axis: Axis) -> int:
        return sheet.freeze_rows if axis == Axis.ROW else sheet.freeze_cols

    @staticmethod
    def _set_freeze_along(sheet: Sheet, axis: Axis, value: int) -> None:
        if axis == Axis.ROW:
            sheet.freeze_rows = value
        else:
            sheet.freeze_cols = value

    def insert_lines(self, sheet: Sheet, axis: Axis, index: int, count: int):
        """Returns (rewritten formulas, rewritten names, table cells).
        Table cells: {(row, col): Content} new lines in tables need (headers,
        calculated formulas); the caller sets them."""
        rewritten, names_old = self._rewrite_formulas(
            lambda t, fs: refshift.insert_lines(t, fs, sheet.name, axis, index, count)
        )
        sheet.cells = positions.insert_lines(sheet.cells, axis, index, count)
        sheet.lines(axis).insert(index, count)
        for part in PARTS:
            if part.insert is not None:
                value = part.insert(getattr(sheet, part.attr), axis, index, count)
                setattr(sheet, part.attr, value)
        table_cells = self._insert_into_tables(sheet, axis, index, count) if sheet.tables else {}
        freeze = self._freeze_along(sheet, axis)
        if index < freeze:
            self._set_freeze_along(sheet, axis, min(axis.limit - 1, freeze + count))
        sheet.invalidate_extent()
        self._rebuild = True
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
        for part in PARTS:
            setattr(sheet, part.attr, part.delete(getattr(sheet, part.attr), axis, index, count))
        old_freeze = (sheet.freeze_rows, sheet.freeze_cols)
        freeze = self._freeze_along(sheet, axis)
        self._set_freeze_along(sheet, axis, freeze - max(0, min(end, freeze) - index))
        sheet.invalidate_extent()
        self._rebuild = True
        return removed, sizes, rewritten, names_old, old_freeze

    def _insert_into_tables(self, sheet: Sheet, axis: Axis, index: int, count: int) -> dict:
        """Move/grow tables. Returns contents for new lines: new column
        headers, calculated column formulas in new data rows."""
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

    # changing these needs a rebuild (structured references may move)
    _REBUILD_ATTRS = frozenset({"tables"})

    def set_sheet_attr(self, sheet: Sheet, attr: str, value):
        """Replace a sheet attribute; returns the old value."""
        old = getattr(sheet, attr)
        setattr(sheet, attr, value)
        if attr == "merges":  # merges block spill areas
            self._pending |= {(sheet, *a) for a in [*sheet.spills, *sheet.blocked_spills]}
        if attr in self._REBUILD_ATTRS:
            self._rebuild = True
        else:
            self._layout = True
        return old

    def set_external(self, external: dict) -> dict:
        """Replace the linked workbooks (paths and values); returns the old ones."""
        old = self.external
        self.external = external
        self._rebuild = True
        return old

    def set_workbook_protection(self, protection):
        """`protection`: core.protection.WorkbookProtection or None; returns the old one."""
        old = self.protection
        self.protection = protection
        self._layout = True
        return old

    # ------------------------------------------------------ tables

    def rename_table(self, old: str, new: str) -> dict[Key, str]:
        """Also renames uses in formulas; returns their old text."""
        sheet, table = table_rules.find(self, old)
        sheet.tables = [replace(t, name=new) if t is table else t for t in sheet.tables]
        rewritten, _ = self._rewrite_formulas(
            lambda t, _fs: table_rules.rename_table(t, old, new), coordinates_too=True
        )
        self._rebuild = True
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

        for (r, c), cell in moving.items():
            if cell.formula is not None:
                tree = moving_formula(cell.formula)
                if tree != cell.formula:
                    cell.formula = tree
                    cell.raw = to_formula(tree)

        # data validation moves with the cells
        src_sheet.validation, moving_rules = validation.extract(src_sheet.validation, src)
        moving_rules = validation.rewrite_formulas(moving_rules, moving_formula)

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
        dst_sheet.validation = validation.remove_area(dst_sheet.validation, dst) + (
            validation.shifted(moving_rules, drow, dcol)
        )
        for part in PARTS:
            if part.move is not None:
                a, b = part.move(
                    getattr(src_sheet, part.attr),
                    src,
                    getattr(dst_sheet, part.attr),
                    drow,
                    dcol,
                    src_sheet is dst_sheet,
                )
                setattr(src_sheet, part.attr, a)
                setattr(dst_sheet, part.attr, b)
        src_sheet.invalidate_extent()
        dst_sheet.invalidate_extent()
        self._rebuild = True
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
        self._reregister(self.calc.name_users(key))
        self._layout = True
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

    # --------------------------------------------- recalc & notify

    def settle(self) -> None:
        """Recalculate now (before flush) so commands can see current values."""
        changed = self._recalculate()
        if self._rebuild:
            self._rebuild = False
            self._layout = True
        self._touched |= changed | self._pending
        self._pending = set()

    def flush(self) -> ChangeSet:
        """Recalculate pending changes and emit "changed"."""
        changed = self._recalculate()
        cs = ChangeSet(changed | self._touched | self._pending, self._rebuild or self._layout)
        self._pending = set()
        self._touched = set()
        self._layout = self._rebuild = False
        self.emit("changed", cs)
        return cs

    def _recalculate(self) -> set:
        """Pending and volatile cells (all after a rebuild); returns changed cells."""
        if self._rebuild:
            return self.calc.recalculate(self.calc.rebuild())
        if self._pending or self.calc.volatile:
            return self.calc.recalculate(self._pending)
        return set()

    # ---------------------------------------------------- commands

    def execute(self, command: Command) -> None:
        inverse = command.apply(self)
        self.history.push(command.label, inverse)
        self.flush()

    def undo(self) -> bool:
        ok = self.history.undo(self)
        if ok:
            self.flush()
        return ok

    def redo(self) -> bool:
        ok = self.history.redo(self)
        if ok:
            self.flush()
        return ok
