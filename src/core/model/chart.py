# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Charts as stored: type, series as formula trees, axes, look."""

from dataclasses import dataclass, replace

from ..base.values import REF
from ..formula import ParseError, parse_formula, to_formula
from ..formula.nodes import ErrorLit, String

TYPES = ("column", "bar", "line", "area", "pie", "doughnut", "scatter")
COMBINABLE = ("column", "line", "area")  # chart types whose series may mix
TRENDLINES = ("linear", "exponential", "logarithmic", "power", "polynomial", "moving_average")
GROUPINGS = ("clustered", "stacked", "percent")  # column, bar, line, area
LEGENDS = ("right", "bottom", "top", "left", "none")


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
    color: str | None = None  # "#rrggbb"; None: the palette's color for its position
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


# --------------------------------------------------------- serialization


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
        return ErrorLit(REF)


def chart_to_dict(chart: Chart) -> dict:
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


def chart_from_dict(data: dict) -> Chart:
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
