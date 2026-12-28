# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Chart series: values read from cells, series built from a range, typed
references, and rewriting that keeps them current.

Series are parsed references (model.chart), so they follow row/column
insert/delete, sheet renames and cut + paste; values are read from calculated
cells at draw time.
"""

from dataclasses import dataclass, field, replace

from ..base.address import Range
from ..base.values import CellError, is_number
from ..formula import ParseError, parse_formula
from ..formula.nodes import Area, Ref, String
from ..model.chart import COMBINABLE, Chart, Series
from ..text.formatting import GENERAL, format_value
from ..text.localization import CANONICAL, NumberLocale

MAX_POINTS = 10_000  # values read per series


def series_kind(chart: Chart, s: Series) -> str:
    """Series' own type in combined charts, else the chart's."""
    if chart.kind in COMBINABLE and s.kind in COMBINABLE:
        return s.kind
    return chart.kind


def on_secondary(chart: Chart, s: Series) -> bool:
    return s.secondary and chart.kind in COMBINABLE


def has_secondary(chart: Chart) -> bool:
    return any(on_secondary(chart, s) for s in chart.series)


# ---------------------------------------------------------- series data


@dataclass(slots=True)
class SeriesData:
    name: str
    values: list  # float or None (gaps: text, blanks, errors)
    number_format: str = GENERAL  # of the first value cell


@dataclass(slots=True)
class ChartData:
    categories: list[str]  # labels (or x values as text for scatter)
    x_values: list  # numbers for scatter charts (None where not a number)
    series: list[SeriesData] = field(default_factory=list)


def _cells(wb, sheet, tree, visible_only: bool = True) -> tuple[list, list[str]]:
    """Values and number formats of the referenced cells, row by row;
    visible_only skips hidden/filtered rows and columns."""
    from ..base.values import FormulaError
    from ..evaluation.evaluator import Context, RangeValue, evaluate_node

    try:
        ref = evaluate_node(tree, Context(wb, sheet, 0, 0))
    except FormulaError:
        return [], []
    if not isinstance(ref, RangeValue):
        return [ref], [GENERAL]
    rows, cols = ref.used_shape() if ref.range.size > MAX_POINTS else (ref.rows, ref.cols)
    values, formats = [], []
    src = ref.sheet
    for i in range(rows):
        r = ref.range.top + i
        if visible_only and src.rows.is_hidden(r):
            continue
        for j in range(cols):
            if len(values) >= MAX_POINTS:
                return values, formats
            c = ref.range.left + j
            if visible_only and src.cols.is_hidden(c):
                continue
            values.append(ref.sheet.value(r, c))
            formats.append(ref.sheet.style(r, c).number_format)
    return values, formats


def data(wb, sheet, chart: Chart, loc: NumberLocale = CANONICAL) -> ChartData:
    """Category labels and series numbers to draw."""
    categories: list[str] = []
    x_values: list = []
    series = []
    for index, s in enumerate(chart.series):
        values, formats = _cells(wb, sheet, s.values)
        numbers = [float(v) if is_number(v) else None for v in values]
        number_format = next(
            (f for v, f in zip(values, formats, strict=True) if is_number(v)), GENERAL
        )
        series.append(SeriesData(series_name(wb, sheet, s, index, loc), numbers, number_format))
        if s.categories is not None and not categories:
            cat_values, cat_formats = _cells(wb, sheet, s.categories)
            categories = [
                format_value(v, f, loc) if not isinstance(v, CellError) else v.code
                for v, f in zip(cat_values, cat_formats, strict=True)
            ]
            x_values = [float(v) if is_number(v) else None for v in cat_values]
    length = max((len(s.values) for s in series), default=0)
    if not categories:
        categories = [str(i + 1) for i in range(length)]
    return ChartData(categories, x_values, series)


def series_name(wb, sheet, s: Series, index: int, loc: NumberLocale = CANONICAL) -> str:
    """Its text, its name cell's value, else "Series n"."""
    if isinstance(s.name, String):
        return s.name.value
    if s.name is not None:
        values, formats = _cells(wb, sheet, s.name, visible_only=False)
        if values and values[0] is not None and not isinstance(values[0], CellError):
            return format_value(values[0], formats[0], loc)
    return _("Series {number}").format(number=index + 1)


# ------------------------------------------------- building from a range


def _ref(sheet_name: str, rng: Range):
    if rng.is_cell:
        return Ref(sheet_name, rng.top, rng.left, True, True)
    return Area(sheet_name, rng.top, rng.left, rng.bottom, rng.right, True, True, True, True)


def from_range(
    sheet,
    rng: Range,
    by_columns: bool | None = None,
    kind: str = "column",
) -> Chart:
    """Chart of rng: series in columns if rows >= cols (unless by_columns); a
    first row/column of text becomes series names / categories."""
    if by_columns is None:
        by_columns = rng.rows >= rng.cols
    lines = rng.cols if by_columns else rng.rows
    length = rng.rows if by_columns else rng.cols

    def line(i: int, start: int) -> Range:
        if by_columns:
            return Range(rng.top + start, rng.left + i, rng.bottom, rng.left + i)
        return Range(rng.top + i, rng.left + start, rng.top + i, rng.right)

    def is_text(r: int, c: int) -> bool:
        v = sheet.value(r, c)
        return isinstance(v, str) and v != ""

    # names: first cells of the lines are text; categories: a first line of text
    first_cells = [
        (rng.top, rng.left + i) if by_columns else (rng.top + i, rng.left) for i in range(lines)
    ]
    has_names = length > 1 and any(is_text(r, c) for r, c in first_cells[1:] or first_cells)
    start = 1 if has_names else 0
    first_line = [
        (rng.top + k, rng.left) if by_columns else (rng.top, rng.left + k)
        for k in range(start, length)
    ]
    has_categories = lines > 1 and any(is_text(r, c) for r, c in first_line)
    name = sheet.name
    categories = _ref(name, line(0, start)) if has_categories else None
    series = []
    for i in range(1 if has_categories else 0, lines):
        r, c = first_cells[i]
        series.append(
            Series(
                _ref(name, line(i, start)),
                _ref(name, Range.cell(r, c)) if has_names else None,
                categories,
            )
        )
    return Chart(kind, tuple(series))


def source(chart: Chart) -> tuple[str, Range, bool] | None:
    """(sheet name, block, by_columns) if the series form one block as
    from_range builds them, else None."""
    refs = [s.values for s in chart.series]
    if not refs or not all(isinstance(r, (Area, Ref)) for r in refs):
        return None
    ranges = [r.range if isinstance(r, Area) else Range.cell(r.row, r.col) for r in refs]
    sheet_name = refs[0].sheet
    if any(r.sheet != sheet_name or r.book is not None for r in refs):
        return None
    by_columns = all(rg.cols == 1 for rg in ranges) and (len(ranges) > 1 or ranges[0].rows > 1)
    block = ranges[0]
    for rg in ranges[1:]:
        block = block.union(rg)
    first = chart.series[0]
    for extra in (first.name, first.categories):
        if isinstance(extra, (Area, Ref)) and extra.sheet == sheet_name:
            rg = extra.range if isinstance(extra, Area) else Range.cell(extra.row, extra.col)
            block = block.union(rg)
    return sheet_name, block, by_columns


# ------------------------------------------- references and serialization


def parse_reference(text: str, default_sheet: str | None = None):
    """Typed reference ("A1:B5", "Sheet2!A1", leading "=" ok) as Ref/Area tree,
    sheet defaulting to default_sheet; None if empty, False if not a plain
    reference (incl. other workbooks and 3D spans)."""
    text = text.strip().removeprefix("=")
    if not text:
        return None
    try:
        tree = parse_formula("=" + text)
    except ParseError:
        return False
    if not isinstance(tree, (Area, Ref)) or tree.book is not None or tree.sheet_end:
        return False
    if tree.sheet is None and default_sheet is not None:
        tree = replace(tree, sheet=default_sheet)
    return tree


def rewrite_chart(chart: Chart, fn) -> Chart:
    """Chart with fn(tree) applied to its series references."""

    def shift(tree):
        return None if tree is None or isinstance(tree, String) else fn(tree)

    series = tuple(
        replace(
            s,
            values=shift(s.values),
            name=s.name if isinstance(s.name, String) else shift(s.name),
            categories=shift(s.categories),
        )
        for s in chart.series
    )
    return replace(chart, series=series)


def rewrite_formulas(drawings: list, fn) -> list:
    """Apply rewrite_chart to the charts among drawings."""
    return [
        d if d.chart is None else replace(d, chart=rewrite_chart(d.chart, fn)) for d in drawings
    ]
