"""Charts (GTK-free): drawings (core.drawings) showing cell series.

Series are parsed references, so they follow row/column insert/delete, sheet
renames and cut + paste; values come from the calc engine at draw time.
"""

from contextlib import suppress
from dataclasses import dataclass, field, replace

from ..formula import ParseError, parse_formula, to_formula
from ..formula.nodes import Area, Ref, String
from ..model.address import Range
from ..model.values import CellError, is_number
from ..presentation.formatting import GENERAL, format_value
from ..presentation.localization import CANONICAL, NumberLocale

TYPES = ("column", "bar", "line", "area", "pie", "doughnut", "scatter")
COMBINABLE = ("column", "line", "area")  # chart types whose series may mix
TRENDLINES = ("linear", "exponential", "logarithmic", "power", "polynomial", "moving_average")
GROUPINGS = ("clustered", "stacked", "percent")  # column, bar, line, area
LEGENDS = ("right", "bottom", "top", "left", "none")
MAX_POINTS = 10_000  # values read per series


@dataclass(frozen=True, slots=True)
class AxisScale:
    """Bounds and number format of a value axis (None/"": automatic)."""

    min: float | None = None
    max: float | None = None
    number_format: str = ""  # "": the format of the data


AUTO = AxisScale()


@dataclass(frozen=True, slots=True)
class Series:
    values: object  # formula tree: a reference (Sheet1!$B$2:$B$9)
    name: object | None = None  # reference to the name cell, or a String
    categories: object | None = None  # reference (x values for scatter charts)
    color: str | None = None  # "#rrggbb"; None: the palette's colour for its position
    secondary: bool = False  # against the value axis on the right (COMBINABLE charts)
    kind: str | None = None  # COMBINABLE type of this series (None: the chart's)
    trendline: str | None = None  # one of TRENDLINES
    trend_order: int = 2  # polynomial order / moving average period
    points: tuple = ()  # pie/doughnut: "#rrggbb" or None per slice

    def __post_init__(self):
        # trailing automatic slices carry no information: (c, None) == (c,)
        points = tuple(self.points)
        while points and points[-1] is None:
            points = points[:-1]
        object.__setattr__(self, "points", points)


@dataclass(frozen=True, slots=True)
class Chart:
    kind: str = "column"
    series: tuple[Series, ...] = ()
    grouping: str = "clustered"
    title: str = ""
    x_title: str = ""
    y_title: str = ""
    legend: str = "right"
    data_labels: bool = False
    value_axis: AxisScale = AUTO
    secondary_axis: AxisScale = AUTO
    x_axis: AxisScale = AUTO  # scatter charts: the horizontal value axis

    @property
    def grouped(self) -> bool:
        """Whether the type supports clustered/stacked/percent grouping."""
        return self.kind in ("column", "bar", "line", "area")


def series_kind(chart: Chart, s: Series) -> str:
    """How a series is drawn: its own type in combined charts, else the chart's."""
    if chart.kind in COMBINABLE and s.kind in COMBINABLE:
        return s.kind
    return chart.kind


def on_secondary(chart: Chart, s: Series) -> bool:
    return s.secondary and chart.kind in COMBINABLE


def has_secondary(chart: Chart) -> bool:
    return any(on_secondary(chart, s) for s in chart.series)


def trend_points(
    kind: str, order: int, xs: list, ys: list, x_from: float, x_to: float, samples: int = 60
) -> list:
    """Trend line points through (xs, ys) over x_from..x_to; [] if unfittable
    (too few points; values ≤ 0 are skipped for exp/log/power fits)."""
    pairs = [(float(x), float(y)) for x, y in zip(xs, ys) if x is not None and y is not None]
    if kind == "moving_average":
        n = max(2, order)
        return [
            (pairs[i][0], sum(y for _x, y in pairs[i - n + 1 : i + 1]) / n)
            for i in range(n - 1, len(pairs))
        ]
    import math

    def fit(pts):  # y = a + b x, least squares
        n = len(pts)
        if n < 2:
            return None
        sx = sum(x for x, _ in pts)
        sy = sum(y for _, y in pts)
        sxx = sum(x * x for x, _ in pts)
        sxy = sum(x * y for x, y in pts)
        d = n * sxx - sx * sx
        if d == 0:
            return None
        b = (n * sxy - sx * sy) / d
        return (sy - b * sx) / n, b

    if kind == "polynomial":
        f = _polyfit(pairs, max(2, min(6, order)))
    elif kind == "linear":
        ab = fit(pairs)
        f = (lambda x: ab[0] + ab[1] * x) if ab else None
    elif kind == "exponential":
        ab = fit([(x, math.log(y)) for x, y in pairs if y > 0])
        f = (lambda x: math.exp(ab[0] + ab[1] * x)) if ab else None
    elif kind == "logarithmic":
        ab = fit([(math.log(x), y) for x, y in pairs if x > 0])
        f = (lambda x: ab[0] + ab[1] * math.log(x)) if ab else None
        x_from = max(x_from, 1e-9)
    elif kind == "power":
        ab = fit([(math.log(x), math.log(y)) for x, y in pairs if x > 0 and y > 0])
        f = (lambda x: math.exp(ab[0]) * x ** ab[1]) if ab else None
        x_from = max(x_from, 1e-9)
    else:
        f = None
    if f is None or x_to <= x_from:
        return []
    out = []
    for i in range(samples + 1):
        x = x_from + (x_to - x_from) * i / samples
        with suppress((OverflowError, ValueError)):
            out.append((x, f(x)))
    return out


def _polyfit(pairs: list, order: int):
    """Least-squares polynomial (normal equations, Gaussian elimination)."""
    if len(pairs) <= order:
        return None
    size = order + 1
    m = [[sum(x ** (i + j) for x, _ in pairs) for j in range(size)] for i in range(size)]
    v = [sum(y * x**i for x, y in pairs) for i in range(size)]
    for col in range(size):
        pivot = max(range(col, size), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-12:
            return None
        m[col], m[pivot], v[col], v[pivot] = m[pivot], m[col], v[pivot], v[col]
        for r in range(size):
            if r != col:
                k = m[r][col] / m[col][col]
                m[r] = [a - k * b for a, b in zip(m[r], m[col])]
                v[r] -= k * v[col]
    coef = [v[i] / m[i][i] for i in range(size)]
    return lambda x: sum(c * x**i for i, c in enumerate(coef))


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
    """Values and number formats of the cells a reference names (row by row),
    skipping hidden and filtered rows/columns if visible_only."""
    from ..formula.evaluator import Context, RangeValue, evaluate_node
    from ..model.values import FormulaError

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
        number_format = next((f for v, f in zip(values, formats) if is_number(v)), GENERAL)
        series.append(SeriesData(series_name(wb, sheet, s, index, loc), numbers, number_format))
        if s.categories is not None and not categories:
            cat_values, cat_formats = _cells(wb, sheet, s.categories)
            categories = [
                format_value(v, f, loc) if not isinstance(v, CellError) else v.code
                for v, f in zip(cat_values, cat_formats)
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
    """Chart of rng: series in columns if rows >= cols (unless by_columns);
    a first row/column holding text becomes series names / categories."""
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
    from_range makes them, else None."""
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


# ------------------------------------------- references and serialisation


def parse_reference(text: str, default_sheet: str | None = None):
    """Typed series/data reference ("A1:B5", "Sheet2!A1", leading "=" allowed)
    as a Ref/Area tree, its sheet defaulting to default_sheet; None if empty,
    False if not a plain reference (other workbooks and 3D spans included)."""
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


def _text(tree) -> str | None:
    if tree is None:
        return None
    return to_formula(tree)[1:]


def _tree(text: str | None):
    if text is None:
        return None
    try:
        return parse_formula("=" + text)
    except ParseError:
        from ..formula.nodes import ErrorLit
        from ..model.values import REF

        return ErrorLit(REF)


def to_dict(chart: Chart) -> dict:
    out: dict = {"type": chart.kind, "series": []}
    for s in chart.series:
        entry = {"values": _text(s.values)}
        if isinstance(s.name, String):
            entry["name_text"] = s.name.value
        elif s.name is not None:
            entry["name"] = _text(s.name)
        if s.categories is not None:
            entry["categories"] = _text(s.categories)
        if s.color:
            entry["color"] = s.color
        if s.secondary:
            entry["secondary"] = True
        if s.kind:
            entry["type"] = s.kind
        if s.trendline:
            entry["trendline"] = s.trendline
            if s.trendline in ("polynomial", "moving_average"):
                entry["trend_order"] = s.trend_order
        if any(s.points):
            entry["points"] = list(s.points)
        out["series"].append(entry)
    defaults = Chart()
    for key in ("grouping", "title", "x_title", "y_title", "legend", "data_labels"):
        if getattr(chart, key) != getattr(defaults, key):
            out[key] = getattr(chart, key)
    for key in ("value_axis", "secondary_axis", "x_axis"):
        scale = getattr(chart, key)
        if scale != AUTO:
            out[key] = {
                k: v
                for k, v in (
                    ("min", scale.min),
                    ("max", scale.max),
                    ("format", scale.number_format),
                )
                if v not in (None, "")
            }
    return out


def from_dict(data: dict) -> Chart:
    kind = data.get("type", "column")
    if kind not in TYPES:
        raise ValueError(f"unknown chart type {kind!r}")
    series = tuple(
        Series(
            _tree(s["values"]),
            String(s["name_text"]) if "name_text" in s else _tree(s.get("name")),
            _tree(s.get("categories")),
            s.get("color") or None,
            bool(s.get("secondary", False)),
            s.get("type") if s.get("type") in COMBINABLE else None,
            s.get("trendline") if s.get("trendline") in TRENDLINES else None,
            int(s.get("trend_order", 2)),
            tuple(p or None for p in s.get("points", ())),
        )
        for s in data.get("series", [])
    )
    chart = Chart(kind, series)
    for key in ("grouping", "title", "x_title", "y_title", "legend", "data_labels"):
        if key in data:
            chart = replace(chart, **{key: data[key]})
    for key in ("value_axis", "secondary_axis", "x_axis"):
        if key in data:
            d = data[key]
            scale = AxisScale(
                float(d["min"]) if "min" in d else None,
                float(d["max"]) if "max" in d else None,
                str(d.get("format", "")),
            )
            chart = replace(chart, **{key: scale})
    if chart.grouping not in GROUPINGS or chart.legend not in LEGENDS:
        raise ValueError("unknown chart grouping or legend position")
    return chart
