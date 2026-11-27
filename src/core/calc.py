"""Dependency tracking and recalculation.

Every formula cell registers its precedents: single cells go into a reverse
index, areas into a per-column index (narrow areas) or a list (wide areas).
On change, the dependents are collected breadth-first and evaluated in
topological order (graphlib); cells on a cycle get #CIRC!.

Array results spill from their formula cell into the empty cells beside and
below it (Sheet.spills); an area that is not free gives #SPILL!. Formulas
reading spilled cells count as dependents of the formula cell; when an area
grows, the cells it newly covers are recalculated in a second round.
"""

from collections import defaultdict, deque
from contextlib import suppress
from graphlib import CycleError, TopologicalSorter
from typing import TYPE_CHECKING, Iterable, Iterator

from .features.names import at_cell, lookup
from .features.tables import find, resolve
from .formula.evaluator import ArrayResult, Context, evaluate_cell
from .formula.functions import FUNCTIONS
from .formula.nodes import Area, Call, Name, Ref, StructRef, function_names, references, walk
from .model.address import MAX_COLS, MAX_ROWS, Range
from .model.sheet import Spill
from .model.values import CIRC, SPILL, FormulaError

if TYPE_CHECKING:
    from .model.sheet import Cell, Sheet
    from .model.workbook import Workbook

Key = tuple["Sheet", int, int]

_NARROW = 32  # areas up to this many columns are indexed per column
_SPILL_ROUNDS = 8  # recalculation rounds for spill areas that changed size


class CalcEngine:
    def __init__(self, workbook: Workbook):
        self.workbook = workbook
        self.clear()

    def clear(self) -> None:
        # formula key -> (cell precedents, area precedents, names used)
        self._precedents: dict[Key, tuple[list[Key], list[tuple[Sheet, Range]], set[str]]] = {}
        self._cell_dependents: dict[Key, set[Key]] = defaultdict(set)
        self._narrow: dict[Sheet, dict[int, set[tuple[int, int, Key]]]] = defaultdict(
            lambda: defaultdict(set)
        )
        self._wide: dict[Sheet, set[tuple[Range, Key]]] = defaultdict(set)
        # casefolded defined name -> formulas using it (defined or not yet)
        self._name_users: dict[str, set[Key]] = defaultdict(set)
        self.volatile: set[Key] = set()

    # ------------------------------------------------------- registration

    def register(self, key: Key, tree) -> None:
        self.unregister(key)
        if tree is None:
            return
        sheet = key[0]
        cells: list[Key] = []
        areas: list[tuple[Sheet, Range]] = []
        refs = list(references(tree))
        # defined names (also nested ones) as seen from this cell
        names: set[str] = set()
        name_trees = self._name_targets(sheet, key[1], key[2], tree, names, set())
        for name in names:
            self._name_users[name].add(key)
        for target in name_trees:
            refs.extend(references(target))
        for ref in refs:
            for target in self._target_sheets(sheet, ref):
                if isinstance(ref, Ref):
                    cells.append((target, ref.row, ref.col))
                elif isinstance(ref, Area):
                    areas.append((target, ref.range))
        # structured references and bare table names (their data); table
        # changes rebuild the whole graph
        if any(sheet_.tables for sheet_ in self.workbook.sheets):
            for node in walk(tree):
                target = None
                if isinstance(node, StructRef):
                    with suppress(FormulaError):
                        target = resolve(self.workbook, sheet, key[1], key[2], node)
                elif (
                    isinstance(node, Name)
                    and node.sheet is None
                    and lookup(self.workbook, sheet, node.name) is None
                ):
                    home, table = find(self.workbook, node.name)
                    if table is not None:
                        target = (home, table.data)
                if target is not None:
                    areas.append(target)
        for k in cells:
            self._cell_dependents[k].add(key)
        for target, rng in areas:
            if rng.cols <= _NARROW:
                cols = self._narrow[target]
                for c in range(rng.left, rng.right + 1):
                    cols[c].add((rng.top, rng.bottom, key))
            else:
                self._wide[target].add((rng, key))
        self._precedents[key] = (cells, areas, names)
        if any(
            FUNCTIONS.get(n) is not None and FUNCTIONS[n].volatile
            for t in (tree, *name_trees)
            for n in function_names(t)
        ):
            self.volatile.add(key)

    def _name_targets(self, sheet, row: int, col: int, tree, names: set, seen: set) -> list:
        """Targets of the defined names in tree (recursively) relative to
        (row, col); adds the casefolded names to `names`."""
        out = []
        for node in walk(tree):
            if isinstance(node, Name):
                name, qualifier = node.name, node.sheet
            elif isinstance(node, Call) and node.name not in FUNCTIONS:
                name, qualifier = node.name, None  # a name holding a LAMBDA
            else:
                continue
            names.add(name.casefold())
            defined = lookup(self.workbook, sheet, name, qualifier)
            if defined is None or id(defined) in seen:
                continue
            seen.add(id(defined))
            target = at_cell(defined.target, row, col)
            out.append(target)
            out.extend(self._name_targets(sheet, row, col, target, names, seen))
        return out

    def _target_sheets(self, home: Sheet, ref) -> list:
        """Sheets a reference points to: several for 3D references, none if
        unknown (evaluates to #REF!, rebuilt when sheets change)."""
        if ref.book is not None:
            return []  # other workbooks change only by updating links (full rebuild)
        if ref.sheet is None:
            return [home]
        first = self.workbook.sheet_by_name(ref.sheet)
        if ref.sheet_end is None:
            return [] if first is None else [first]
        last = self.workbook.sheet_by_name(ref.sheet_end)
        if first is None or last is None:
            return []
        sheets = self.workbook.sheets
        i, j = sorted((sheets.index(first), sheets.index(last)))
        return sheets[i : j + 1]

    def unregister(self, key: Key) -> None:
        entry = self._precedents.pop(key, None)
        self.volatile.discard(key)
        if entry is None:
            return
        cells, areas, names = entry
        for name in names:
            users = self._name_users.get(name)
            if users is not None:
                users.discard(key)
                if not users:
                    del self._name_users[name]
        for k in cells:
            deps = self._cell_dependents.get(k)
            if deps is not None:
                deps.discard(key)
                if not deps:
                    del self._cell_dependents[k]
        for target, rng in areas:
            # .get(): indexing the defaultdicts would create empty entries
            if rng.cols <= _NARROW:
                cols = self._narrow.get(target)
                if cols is None:
                    continue
                for c in range(rng.left, rng.right + 1):
                    col = cols.get(c)
                    if col is not None:
                        col.discard((rng.top, rng.bottom, key))
                        if not col:
                            del cols[c]
                if not cols:
                    del self._narrow[target]
            else:
                wide = self._wide.get(target)
                if wide is not None:
                    wide.discard((rng, key))
                    if not wide:
                        del self._wide[target]

    def rebuild(self) -> list[Key]:
        """Re-register all formulas and reset spills; returns all formula keys."""
        self.clear()
        keys = []
        for sheet in self.workbook.sheets:
            sheet.spills.clear()
            sheet.spilled.clear()
            sheet.blocked_spills.clear()
            sheet.invalidate_extent()
            for (r, c), cell in sheet.cells.items():
                if cell.formula is not None:
                    key = (sheet, r, c)
                    self.register(key, cell.formula)
                    keys.append(key)
        return keys

    def name_users(self, name: str) -> set[Key]:
        """Formulas using the (casefolded) defined name."""
        return set(self._name_users.get(name, ()))

    # -------------------------------------------------------- evaluation

    def dependents(self, key: Key) -> Iterator[Key]:
        yield from self._cell_dependents.get(key, ())
        sheet, r, c = key
        narrow = self._narrow.get(sheet)
        if narrow is not None:
            for top, bottom, k in narrow.get(c, ()):
                if top <= r <= bottom:
                    yield k
        for rng, k in self._wide.get(sheet, ()):
            if rng.contains(r, c):
                yield k
        # readers of the spilled cells depend on the formula cell
        spill = sheet.spills.get((r, c)) if sheet.spills else None
        if spill is not None:
            for k in self._area_dependents(sheet, spill.area):
                if k != key:
                    yield k

    def _area_dependents(self, sheet: Sheet, area: Range) -> Iterator[Key]:
        """Formulas reading any cell of area."""
        if area.size <= 4096:
            for rr in range(area.top, area.bottom + 1):
                for cc in range(area.left, area.right + 1):
                    yield from self._cell_dependents.get((sheet, rr, cc), ())
        else:
            for (s, rr, cc), deps in self._cell_dependents.items():
                if s is sheet and area.contains(rr, cc):
                    yield from deps
        narrow = self._narrow.get(sheet)
        if narrow is not None:
            for cc in range(area.left, area.right + 1):
                for top, bottom, k in narrow.get(cc, ()):
                    if top <= area.bottom and bottom >= area.top:
                        yield k
        for rng, k in self._wide.get(sheet, ()):
            if rng.intersect(area) is not None:
                yield k

    def recalculate(self, changed: Iterable[Key], _round: int = 0) -> set[Key]:
        """Recompute what depends on `changed` and the volatile cells; returns
        the keys whose value may have changed (spilled cells included)."""
        start = set(changed) | (self.volatile if _round == 0 else set())
        # formulas whose spill area is blocked try again when a cell there changes
        blocked = [
            (s, a, area) for s in self.workbook.sheets for a, area in s.blocked_spills.items()
        ]
        if blocked:
            start |= {
                (s, *a)
                for s, a, area in blocked
                for sheet, r, c in list(start)
                if sheet is s and area.contains(r, c)
            }
        graph: dict[Key, set[Key]] = {}
        seen = set(start)
        queue = deque(start)
        while queue:
            x = queue.popleft()
            graph.setdefault(x, set())
            for d in self.dependents(x):
                graph.setdefault(d, set()).add(x)
                if d not in seen:
                    seen.add(d)
                    queue.append(d)

        cyclic: set[Key] = set()
        while True:
            try:
                order = list(TopologicalSorter(graph).static_order())
                break
            except CycleError as e:
                cycle = set(e.args[1])
                cyclic |= cycle
                for k in cycle:
                    graph.pop(k, None)
                for preds in graph.values():
                    preds -= cycle

        spilled: set[Key] = set()  # spilled cells whose value changed
        fresh: set[Key] = set()  # of them: newly covered, readers not yet updated
        for sheet, r, c in cyclic:
            cell = sheet.cells.get((r, c))
            if cell is not None and cell.formula is not None:
                self._set_result(sheet, r, c, cell, CIRC, spilled, fresh)

        wb = self.workbook
        for key in order:
            sheet, r, c = key
            cell = sheet.cells.get((r, c))
            if cell is not None and cell.formula is not None:
                if cell.fallback is not None:
                    result = cell.fallback  # imported result, not calculable here
                else:
                    result = evaluate_cell(cell.formula, Context(wb, sheet, r, c))
                self._set_result(sheet, r, c, cell, result, spilled, fresh)
        seen |= spilled
        if spilled and _round < _SPILL_ROUNDS:
            # formulas blocked by cells that are free now try again
            retry = set(fresh)
            for sheet, r, c in spilled:
                for anchor, area in sheet.blocked_spills.items():
                    if area.contains(r, c):
                        retry.add((sheet, *anchor))
            if retry:
                seen |= self.recalculate(retry, _round + 1)
        return seen

    # ------------------------------------------------------------ spills

    def _set_result(
        self, sheet: Sheet, r: int, c: int, cell: Cell, result, changed: set, fresh: set
    ) -> None:
        """Store a value or spill an array; adds spilled cells whose value
        changed to `changed`, newly covered ones to `fresh`."""
        anchor = (r, c)
        if not isinstance(result, ArrayResult):
            sheet.blocked_spills.pop(anchor, None)
            cell.value = result
            changed |= self.drop_spill(sheet, r, c)
            return
        values = result.values
        area = Range(r, c, r + len(values) - 1, c + len(values[0]) - 1)
        if area.bottom >= MAX_ROWS or area.right >= MAX_COLS or self._blocked(sheet, anchor, area):
            sheet.blocked_spills[anchor] = Range(
                r, c, min(area.bottom, MAX_ROWS - 1), min(area.right, MAX_COLS - 1)
            )
            cell.value = SPILL
            changed |= self.drop_spill(sheet, r, c)
            return
        sheet.blocked_spills.pop(anchor, None)
        cell.value = values[0][0]
        old = sheet.spills.get(anchor)
        new = Spill(area, values)
        sheet.spills[anchor] = new
        if old is not None and old.area == area:
            for rr in range(area.top, area.bottom + 1):
                for cc in range(area.left, area.right + 1):
                    a, b = old.value(rr, cc), new.value(rr, cc)
                    if (rr, cc) != anchor and (a != b or type(a) is not type(b)):
                        changed.add((sheet, rr, cc))
            return
        if old is not None:
            for rr in range(old.area.top, old.area.bottom + 1):
                for cc in range(old.area.left, old.area.right + 1):
                    if sheet.spilled.get((rr, cc)) == anchor:
                        del sheet.spilled[(rr, cc)]
                        changed.add((sheet, rr, cc))
        for rr in range(area.top, area.bottom + 1):
            for cc in range(area.left, area.right + 1):
                if (rr, cc) != anchor:
                    sheet.spilled[(rr, cc)] = anchor
                    changed.add((sheet, rr, cc))
                    if old is None or not old.area.contains(rr, cc):
                        fresh.add((sheet, rr, cc))
        sheet.invalidate_extent()

    @staticmethod
    def _blocked(sheet: Sheet, anchor: tuple[int, int], area: Range) -> bool:
        """Whether area holds content, another spill, a merge or a table."""
        cells = sheet.cells
        if area.size <= len(cells):
            for rr in range(area.top, area.bottom + 1):
                for cc in range(area.left, area.right + 1):
                    cell = cells.get((rr, cc))
                    if cell is not None and cell.raw and (rr, cc) != anchor:
                        return True
        elif any(
            cell.raw and area.contains(rr, cc) and (rr, cc) != anchor
            for (rr, cc), cell in cells.items()
        ):
            return True
        if any(
            owner != anchor and area.contains(rr, cc) for (rr, cc), owner in sheet.spilled.items()
        ):
            return True
        if sheet.merges and sheet.merges_in(area):
            return True
        return any(t.range.intersect(area) is not None for t in sheet.tables)

    @staticmethod
    def drop_spill(sheet: Sheet, r: int, c: int) -> set[Key]:
        """Remove the spill of the formula cell; returns the cells it covered."""
        spill = sheet.spills.pop((r, c), None)
        if spill is None:
            return set()
        out = set()
        for rr in range(spill.area.top, spill.area.bottom + 1):
            for cc in range(spill.area.left, spill.area.right + 1):
                if sheet.spilled.get((rr, cc)) == (r, c):
                    del sheet.spilled[(rr, cc)]
                    out.add((sheet, rr, cc))
        sheet.invalidate_extent()
        return out
