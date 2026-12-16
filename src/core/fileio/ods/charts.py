# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Charts as embedded ODF chart documents ("Object 1/content.xml").

Series refer to sheet ranges; the local-table copies the values for other programs.
"""

from dataclasses import replace
from xml.sax.saxutils import escape, quoteattr

from ...base.values import is_number
from ...features import chart_series
from ...formula.nodes import Area, Ref, String
from ...model.chart import AUTO, COMBINABLE, AxisScale, Chart, Series
from ...text.formatting import GENERAL
from . import numbers
from .common import (
    XMLNS,
    AddressError,
    address,
    attr,
    paragraphs_text,
    parse_range,
    px_length,
    q,
)

# ODF chart classes <-> Exqui kinds (chart:bar with chart:vertical="false": columns)
_CLASSES = {
    "bar": "column",
    "line": "line",
    "area": "area",
    "circle": "pie",
    "ring": "doughnut",
    "scatter": "scatter",
}
_CLASS_OUT = {"column": "bar", "bar": "bar", **{v: k for k, v in _CLASSES.items() if v != "column"}}
_LEGENDS = {"end": "right", "start": "left", "top": "top", "bottom": "bottom"}
_LEGEND_OUT = {v: k for k, v in _LEGENDS.items()}
_TRENDS = {
    "linear": "linear",
    "exponential": "exponential",
    "logarithmic": "logarithmic",
    "power": "power",
    "polynomial": "polynomial",
    "moving-average": "moving_average",
}
_TREND_OUT = {v: k for k, v in _TRENDS.items()}


# ------------------------------------------------------------------- reading


class _Styles:
    def __init__(self, roots):
        self.by_name: dict = {}
        self.data: dict = {}
        for root in roots:
            for el in root.iter():
                name = attr(el, "style:name")
                if name is None:
                    continue
                if el.tag == q("style:style"):
                    self.by_name[name] = el
                elif numbers.is_data_style(el):
                    self.data[name] = el

    def prop(self, name: str | None, kind: str, key: str):
        """Attribute `key` of the style's <style:{kind}-properties>."""
        el = self.by_name.get(name or "")
        if el is None:
            return None
        props = el.find(q(f"style:{kind}-properties"))
        return None if props is None else attr(props, key)


def _trend_key(trend: str | None) -> str:
    """Style attribute holding the trend line's order or period."""
    return "chart:regression-period" if trend == "moving_average" else "chart:regression-max-degree"


def _absolute(node):
    """Absolute, as Excel's chart references are."""
    if isinstance(node, Ref):
        return replace(node, row_abs=True, col_abs=True)
    if isinstance(node, Area):
        return replace(node, top_abs=True, left_abs=True, bottom_abs=True, right_abs=True)
    return node


def _reference(text: str | None):
    """First range of an address list, absolute; None if unreadable."""
    if not text:
        return None
    first = text.split(maxsplit=1)[0] if "'" not in text else _first_quoted(text)
    try:
        node = parse_range(first)
    except AddressError:
        return None
    return _absolute(node) if node.sheet is not None else None


def _first_quoted(text: str) -> str:
    quoted = False
    for i, ch in enumerate(text):
        if ch == "'":
            quoted = not quoted
        elif ch.isspace() and not quoted:
            return text[:i]
    return text


def _title(element) -> str:
    title = element.find(q("chart:title")) if element is not None else None
    return paragraphs_text(title) if title is not None else ""


def _scale(styles: _Styles, axis) -> AxisScale:
    if axis is None:
        return AUTO
    name = attr(axis, "chart:style-name")

    def number(key):
        value = styles.prop(name, "chart", key)
        try:
            return float(value) if value is not None else None
        except ValueError:
            return None

    fmt = ""
    if styles.prop(name, "chart", "chart:link-data-style-to-source") == "false":
        element = styles.by_name.get(name or "")
        data_style = attr(element, "style:data-style-name") if element is not None else None
        if data_style:
            fmt = numbers.to_code(data_style, styles.data)
            fmt = "" if fmt == GENERAL else fmt
    return AxisScale(number("chart:minimum"), number("chart:maximum"), fmt)


def read(content_root, styles_root, report) -> Chart | None:
    """Chart of an embedded chart document; None (reported) if unsupported."""
    chart_el = content_root.find(f"{q('office:body')}/{q('office:chart')}/{q('chart:chart')}")
    if chart_el is None:
        report.add(_("embedded objects other than charts"))
        return None
    styles = _Styles([r for r in (content_root, styles_root) if r is not None])
    cls = (attr(chart_el, "chart:class") or "").partition(":")[2]
    kind = _CLASSES.get(cls)
    plot = chart_el.find(q("chart:plot-area"))
    if kind is None or plot is None:
        report.add(_("charts of unsupported types"))
        return None
    plot_style = attr(plot, "chart:style-name")
    if kind == "column" and styles.prop(plot_style, "chart", "chart:vertical") == "true":
        kind = "bar"
    grouping = "clustered"
    if styles.prop(plot_style, "chart", "chart:percentage") == "true":
        grouping = "percent"
    elif styles.prop(plot_style, "chart", "chart:stacked") == "true":
        grouping = "stacked"
    axes = {attr(a, "chart:name") or "": a for a in plot.findall(q("chart:axis"))}
    x_axis = axes.get("primary-x") or next(
        (a for a in plot.findall(q("chart:axis")) if attr(a, "chart:dimension") == "x"), None
    )
    y_axis = axes.get("primary-y") or next(
        (a for a in plot.findall(q("chart:axis")) if attr(a, "chart:dimension") == "y"), None
    )
    categories = None
    if x_axis is not None:
        found = x_axis.find(q("chart:categories"))
        if found is not None:
            categories = _reference(attr(found, "table:cell-range-address"))
    series = []
    labels = False
    for s in plot.findall(q("chart:series")):
        values = _reference(attr(s, "chart:values-cell-range-address"))
        if values is None:
            continue
        style = attr(s, "chart:style-name")
        name = _reference(attr(s, "chart:label-cell-address"))
        literal = attr(s, "loext:label-string")
        if name is None and literal:
            name = String(literal[1:-1] if literal.startswith('"') else literal)
        domain = s.find(q("chart:domain"))
        x_values = None
        if domain is not None:
            x_values = _reference(attr(domain, "table:cell-range-address"))
        s_kind = _CLASSES.get((attr(s, "chart:class") or "").partition(":")[2])
        color = styles.prop(style, "graphic", "draw:fill-color")
        if kind in ("line", "scatter") or s_kind == "line":
            color = styles.prop(style, "graphic", "svg:stroke-color") or color
        if styles.prop(style, "chart", "chart:data-label-number") in ("value", "percentage"):
            labels = True
        trend, order = None, 2
        curve = s.find(q("chart:regression-curve"))
        if curve is not None:
            curve_style = attr(curve, "chart:style-name")
            trend = _TRENDS.get(styles.prop(curve_style, "chart", "chart:regression-type") or "")
            key = _trend_key(trend)
            try:
                order = int(styles.prop(curve_style, "chart", key) or 2)
            except ValueError:
                order = 2
        points = []
        for p in s.findall(q("chart:data-point")):
            try:
                repeat = int(attr(p, "chart:repeated", "1") or 1)
            except ValueError:
                repeat = 1
            point_color = styles.prop(attr(p, "chart:style-name"), "graphic", "draw:fill-color")
            points.extend([point_color] * min(repeat, 1000))
        series.append(
            Series(
                values,
                name,
                x_values if kind == "scatter" else categories,
                color,
                attr(s, "chart:attached-axis") == "secondary-y",
                s_kind if s_kind in COMBINABLE and s_kind != kind and kind in COMBINABLE else None,
                trend,
                order,
                tuple(points) if kind in ("pie", "doughnut") else (),
            )
        )
    if not series:
        report.add(_("charts without data Exqui can read"))
        return None
    legend_el = chart_el.find(q("chart:legend"))
    legend = "none"
    if legend_el is not None:
        legend = _LEGENDS.get(attr(legend_el, "chart:legend-position") or "end", "right")
    return Chart(
        kind,
        tuple(series),
        grouping if kind in ("column", "bar", "line", "area") else "clustered",
        _title(chart_el),
        _title(x_axis),
        _title(y_axis),
        legend,
        labels,
        _scale(styles, y_axis),
        _scale(styles, axes.get("secondary-y")),
        _scale(styles, x_axis) if kind == "scatter" else AUTO,
    )


# ------------------------------------------------------------------- writing


def _address(tree) -> str | None:
    if isinstance(tree, (Ref, Area)) and tree.sheet is not None and tree.book is None:
        if isinstance(tree, Area) and tree.sheet_end is not None:
            return None
        plain = (
            replace(tree, row_abs=False, col_abs=False)
            if isinstance(tree, Ref)
            else replace(tree, top_abs=False, left_abs=False, bottom_abs=False, right_abs=False)
        )
        text = address(plain, sheet_abs=False)
        if isinstance(plain, Area) and plain.kind == "cells":
            # 'S'.A1:'S'.B6, as LibreOffice writes chart ranges
            first, _sep, last = text.partition(":")
            sheet = first[: first.rindex(".")]
            return f"{first}:{sheet}{last}"
        return text
    return None


def ranges(chart: Chart) -> list[str]:
    """Addresses the chart reads (draw:notify-on-update-of-ranges)."""
    out = []
    for s in chart.series:
        for tree in (s.categories, s.values, s.name):
            text = _address(tree)
            if text and text not in out:
                out.append(text)
    return out


class _StyleList:
    def __init__(self):
        self.items: list[str] = []

    def add(self, chart_props: str = "", graphic: str = "", data_style: str | None = None) -> str:
        name = f"ch{len(self.items) + 1}"
        extra = f" style:data-style-name={quoteattr(data_style)}" if data_style else ""
        body = ""
        if chart_props:
            body += f"<style:chart-properties{chart_props}/>"
        if graphic:
            body += f"<style:graphic-properties{graphic}/>"
        self.items.append(
            f'<style:style style:name="{name}" style:family="chart"{extra}>{body}</style:style>'
        )
        return name


def _title_xml(text: str, tag: str = "chart:title") -> str:
    if not text:
        return ""
    return f"<{tag}><text:p>{escape(text)}</text:p></{tag}>"


def write(chart: Chart, wb, sheet, width_px: float, height_px: float) -> str:
    """content.xml of the chart document."""
    styles = _StyleList()
    data_styles: list[str] = []
    kind = chart.kind
    root_style = styles.add(graphic=' draw:stroke="none"')
    plot_props = ""
    if kind == "bar":
        plot_props += ' chart:vertical="true"'
    if chart.grouped and chart.grouping == "stacked":
        plot_props += ' chart:stacked="true"'
    elif chart.grouped and chart.grouping == "percent":
        plot_props += ' chart:percentage="true"'
    if kind == "doughnut":
        plot_props += ' chart:pie-offset="0"'
    plot_style = styles.add(plot_props + ' chart:include-hidden-cells="false"')

    def axis_style(scale: AxisScale, visible: bool = True, position: str = "") -> str:
        props = ' chart:display-label="true"'
        if scale.min is not None:
            props += f' chart:minimum="{scale.min:g}"'
        if scale.max is not None:
            props += f' chart:maximum="{scale.max:g}"'
        data_style = None
        if scale.number_format:
            data_style = f"N{len(data_styles) + 1}"
            data_styles.extend(numbers.to_styles(scale.number_format, data_style))
            props += ' chart:link-data-style-to-source="false"'
        if not visible:
            props += ' chart:visible="false"'
        if position:
            props += f' chart:axis-position="{position}"'
        return styles.add(props, data_style=data_style)

    cls = _CLASS_OUT.get(kind, "bar")
    out = [
        (
            f'<chart:chart svg:width="{px_length(width_px)}" svg:height="{px_length(height_px)}"'
            f' chart:class="chart:{cls}" chart:style-name="{root_style}">'
        )
    ]
    out.append(_title_xml(chart.title))
    if chart.legend != "none":
        out.append(
            f'<chart:legend chart:legend-position="{_LEGEND_OUT.get(chart.legend, "end")}"'
            f' style:legend-expansion="high"/>'
        )
    all_ranges = " ".join(ranges(chart))
    out.append(
        f'<chart:plot-area chart:style-name="{plot_style}"'
        f" table:cell-range-address={quoteattr(all_ranges)}>"
    )
    categories = next((s.categories for s in chart.series if s.categories is not None), None)
    if kind not in ("pie", "doughnut"):
        x_scale = chart.x_axis if kind == "scatter" else AUTO
        cats = ""
        if kind != "scatter" and _address(categories):
            cats = f"<chart:categories table:cell-range-address={quoteattr(_address(categories))}/>"
        out.append(
            f'<chart:axis chart:dimension="x" chart:name="primary-x"'
            f' chart:style-name="{axis_style(x_scale)}">'
            f"{_title_xml(chart.x_title)}{cats}</chart:axis>"
        )
        out.append(
            f'<chart:axis chart:dimension="y" chart:name="primary-y"'
            f' chart:style-name="{axis_style(chart.value_axis)}">'
            f'{_title_xml(chart.y_title)}<chart:grid chart:class="major"/></chart:axis>'
        )
        if chart_series.has_secondary(chart):
            out.append(
                f'<chart:axis chart:dimension="y" chart:name="secondary-y"'
                f' chart:style-name="{axis_style(chart.secondary_axis, position="end")}"/>'
            )
    for s in chart.series:
        values = _address(s.values)
        if values is None:
            continue
        s_kind = chart_series.series_kind(chart, s)
        graphic = ""
        if s.color:
            graphic = f' draw:fill-color="{s.color}" svg:stroke-color="{s.color}"'
        props = ' chart:data-label-number="value"' if chart.data_labels else ""
        series_style = styles.add(props, graphic)
        attrs_ = (
            f' chart:style-name="{series_style}" chart:values-cell-range-address={quoteattr(values)}'
            f' chart:class="chart:{_CLASS_OUT.get(s_kind, "bar")}"'
        )
        if chart_series.on_secondary(chart, s):
            attrs_ += ' chart:attached-axis="secondary-y"'
        elif kind not in ("pie", "doughnut"):
            attrs_ += ' chart:attached-axis="primary-y"'
        label = _address(s.name)
        if label:
            attrs_ += f" chart:label-cell-address={quoteattr(label)}"
        elif isinstance(s.name, String):
            attrs_ += f" loext:label-string={quoteattr(chr(34) + s.name.value + chr(34))}"
        inner = []
        x_values = _address(s.categories) if kind == "scatter" else None
        if x_values:
            inner.append(f"<chart:domain table:cell-range-address={quoteattr(x_values)}/>")
        if s.trendline:
            key = _trend_key(s.trendline)
            curve_style = styles.add(
                f' chart:regression-type="{_TREND_OUT[s.trendline]}" {key}="{s.trend_order}"'
            )
            inner.append(f'<chart:regression-curve chart:style-name="{curve_style}"/>')
        for color in s.points:
            if color:
                point_style = styles.add(graphic=f" draw:fill-color={quoteattr(color)}")
                inner.append(f'<chart:data-point chart:style-name="{point_style}"/>')
            else:
                inner.append("<chart:data-point/>")
        out.append(f"<chart:series{attrs_}>{''.join(inner)}</chart:series>")
    if kind not in ("pie", "doughnut"):
        out.append("<chart:wall/><chart:floor/>")
    out.append("</chart:plot-area>")
    out.append(_local_table(chart, wb, sheet))
    out.append("</chart:chart>")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<office:document-content {XMLNS} office:version="1.3">'
        f"<office:automatic-styles>{''.join(data_styles)}{''.join(styles.items)}</office:automatic-styles>"
        f"<office:body><office:chart>{''.join(out)}</office:chart></office:body>"
        "</office:document-content>"
    )


def _cell(value) -> str:
    if is_number(value):
        return (
            f'<table:table-cell office:value-type="float" office:value="{float(value)!r}">'
            f"<text:p>{float(value):g}</text:p></table:table-cell>"
        )
    if value is None:
        return "<table:table-cell/>"
    return (
        '<table:table-cell office:value-type="string">'
        f"<text:p>{escape(str(value))}</text:p></table:table-cell>"
    )


def _local_table(chart: Chart, wb, sheet) -> str:
    """Copy of the chart's data: categories, then a column per series."""
    data = chart_series.data(wb, sheet, chart)
    columns = [s.values for s in data.series]
    rows = max([len(data.categories), *(len(c) for c in columns)], default=0)
    head = "<table:table-cell/>" + "".join(_cell(s.name) for s in data.series)
    body = []
    for i in range(rows):
        label = data.categories[i] if i < len(data.categories) else str(i + 1)
        values = "".join(_cell(c[i] if i < len(c) else None) for c in columns)
        body.append(f"<table:table-row>{_cell(label)}{values}</table:table-row>")
    count = max(1, len(columns))
    return (
        '<table:table table:name="local-table">'
        "<table:table-header-columns><table:table-column/></table:table-header-columns>"
        "<table:table-columns>"
        f'<table:table-column table:number-columns-repeated="{count}"/>'
        "</table:table-columns>"
        f"<table:table-header-rows><table:table-row>{head}</table:table-row></table:table-header-rows>"
        f"<table:table-rows>{''.join(body)}</table:table-rows>"
        "</table:table>"
    )


STYLES_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    f'<office:document-styles {XMLNS} office:version="1.3"><office:styles/></office:document-styles>'
)
