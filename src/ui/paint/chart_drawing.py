# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Cairo chart drawing for screen and print. Coordinates in px; the caller translates to the
chart's corner."""

import math

from gi.repository import Pango, PangoCairo

from ...core.features import chart_series
from ...core.features.chart_series import ChartData
from ...core.model.chart import Chart
from ...core.text.formatting import format_value
from ...core.text.localization import CANONICAL, NumberLocale
from ...core.util import regression
from ...core.util.colors import contrast_text
from ..util import color_conversion

# GNOME palette: blue, green, yellow, orange, red, purple, brown, teal
PALETTE = [
    (0.21, 0.52, 0.89),
    (0.18, 0.76, 0.49),
    (0.96, 0.76, 0.07),
    (1.00, 0.47, 0.00),
    (0.88, 0.11, 0.14),
    (0.57, 0.25, 0.67),
    (0.60, 0.42, 0.27),
    (0.13, 0.63, 0.66),
]
PAD = 10.0


def texture(chart: Chart, data: ChartData, width: float, height: float, font, loc=CANONICAL):
    """Chart as a Gdk.Texture on white."""
    import io

    import cairo
    from gi.repository import Gdk, GLib

    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(1, round(width)), max(1, round(height)))
    draw(cairo.Context(surface), chart, data, width, height, font, (0, 0, 0), (1, 1, 1), loc)
    png = io.BytesIO()
    surface.write_to_png(png)
    return Gdk.Texture.new_from_bytes(GLib.Bytes.new(png.getvalue()))


def color(index: int) -> tuple[float, float, float]:
    return PALETTE[index % len(PALETTE)]


def series_color(chart: Chart, index: int) -> tuple[float, float, float]:
    """Series' own color, else the palette's for its position."""
    own = chart.series[index].color if index < len(chart.series) else None
    return _rgb(own) or color(index)


def _rgb(text: str | None):
    if text and len(text) == 7 and text.startswith("#"):
        try:
            return tuple(int(text[i : i + 2], 16) / 255 for i in (1, 3, 5))
        except ValueError:
            return None
    return None


def slice_color(chart: Chart, index: int) -> tuple[float, float, float]:
    """Pie slice's own color (first series' points), else the palette's."""
    points = chart.series[0].points if chart.series else ()
    return (_rgb(points[index]) if index < len(points) else None) or color(index)


def nice_ticks(low: float, high: float, count: int = 5) -> list[float]:
    """Round axis values covering low..high (about `count` steps of 1, 2 or 5 × 10^n)."""
    if high <= low:
        high = low + 1
    raw = (high - low) / count
    magnitude = 10 ** math.floor(math.log10(raw))
    step = next(m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude >= raw)
    start = math.floor(low / step) * step
    ticks = []
    value = start
    while value < high + step * 0.5 and len(ticks) < 50:
        ticks.append(round(value, 12))
        value += step
    if ticks[-1] < high:
        ticks.append(round(value, 12))
    return ticks


def fit_range(low: float, high: float) -> tuple[float, float]:
    """Value range to show for data low..high

    Special-cased to show zero when the data crosses it or comes close to it (within a quarter the
    data's spread) or all values are equal. Otherwise the far end gets a small margin so the extreme
    values don't sit on the axis line.
    """
    span = high - low
    if span <= 0:  # all values equal: nothing to hug
        return min(low, 0.0), max(high, 0.0)
    if low >= 0 and low <= span * 0.25:
        return 0.0, max(high, 0.0)
    if high <= 0 and -high <= span * 0.25:
        return min(low, 0.0), 0.0
    margin = span * 0.05
    if low > 0:
        return max(0.0, low - margin), high
    if high < 0:
        return low, min(0.0, high + margin)
    return low, high


class _Painter:
    def __init__(self, cr, font: Pango.FontDescription, fg, bg, loc: NumberLocale):
        self.cr, self.fg, self.bg, self.loc = cr, fg, bg, loc
        # labels slightly smaller than cell text
        self.font = font.copy()
        self.font.set_size(max(1, int(font.get_size() * 0.85)))

    def layout(self, text: str, bold: bool = False, scale: float = 1.0, width: float | None = None):
        layout = PangoCairo.create_layout(self.cr)
        font = self.font.copy()
        if scale != 1.0:
            font.set_size(int(font.get_size() * scale))
        if bold:
            font.set_weight(Pango.Weight.BOLD)
        layout.set_font_description(font)
        layout.set_text(text, -1)
        if width is not None:
            layout.set_width(max(1, int(width * Pango.SCALE)))
            layout.set_ellipsize(Pango.EllipsizeMode.END)
        return layout

    @staticmethod
    def size(layout) -> tuple[float, float]:
        w, h = layout.get_pixel_size()
        return float(w), float(h)

    def text(self, layout, x: float, y: float, rgb=None) -> None:
        self.cr.set_source_rgb(*(rgb or self.fg))
        self.cr.move_to(x, y)
        PangoCairo.show_layout(self.cr, layout)

    def faint(self, alpha: float = 0.25):
        self.cr.set_source_rgba(*self.fg, alpha)


DARK_BACKGROUND = (0.17, 0.17, 0.17)  # charts on screen in dark mode


def draw_for_widget(cr, widget, workbook, sheet, chart: Chart, width, height, loc) -> None:
    """In the widget's text color and font, on a light/dark-style background."""
    from gi.repository import Adw

    fg = widget.get_color()
    dark = Adw.StyleManager.get_default().get_dark()
    font = widget.get_pango_context().get_font_description()
    draw(
        cr,
        chart,
        chart_series.data(workbook, sheet, chart, loc),
        width,
        height,
        font,
        (fg.red, fg.green, fg.blue),
        DARK_BACKGROUND if dark else (1.0, 1.0, 1.0),
        loc,
    )


def draw(
    cr,
    chart: Chart,
    data: ChartData,
    width: float,
    height: float,
    font,
    fg,
    bg,
    loc: NumberLocale = CANONICAL,
) -> None:
    """Draw into width × height px at the current origin."""
    p = _Painter(cr, font, fg, bg, loc)
    cr.save()
    cr.rectangle(0, 0, width, height)
    cr.clip()
    cr.set_source_rgb(*bg)
    cr.paint()
    p.faint(0.2)
    cr.set_line_width(1)
    cr.rectangle(0.5, 0.5, width - 1, height - 1)
    cr.stroke()
    x0, y0, x1, y1 = PAD, PAD, width - PAD, height - PAD
    if chart.title:
        title = p.layout(chart.title, bold=True, scale=1.3, width=x1 - x0)
        tw, th = p.size(title)
        p.text(title, (width - tw) / 2, y0)
        y0 += th + PAD / 2
    pie = chart.kind in ("pie", "doughnut")
    if pie:
        items = list(data.categories)
    else:
        items = [s.name for s in data.series]
    if chart.legend != "none" and items and (pie or len(items) > 1 or chart.legend):
        # pie slices take the palette by category, other charts the series' colors
        colors = [
            slice_color(chart, i) if pie else series_color(chart, i) for i in range(len(items))
        ]
        x0, y0, x1, y1 = _legend(p, chart.legend, items, colors, x0, y0, x1, y1)
    if x1 - x0 < 20 or y1 - y0 < 20 or not data.series:
        cr.restore()
        return
    if pie:
        _pie(p, chart, data, x0, y0, x1, y1)
    elif chart.kind == "scatter":
        _scatter(p, chart, data, x0, y0, x1, y1)
    else:
        _bars_and_lines(p, chart, data, x0, y0, x1, y1)
    cr.restore()


def _legend(p: _Painter, where: str, items: list[str], colors: list, x0, y0, x1, y1):
    """Returns the area left for the plot."""
    swatch = 10.0
    layouts = [p.layout(text, width=160) for text in items]
    sizes = [p.size(lay) for lay in layouts]
    line_h = max(h for _w, h in sizes) + 4
    cr = p.cr
    if where in ("right", "left"):
        width = min(170.0, max(w for w, _h in sizes) + swatch + 8)
        x = x1 - width if where == "right" else x0
        y = (y0 + y1) / 2 - line_h * len(items) / 2
        for i, (lay, _size) in enumerate(zip(layouts, sizes, strict=True)):
            cr.set_source_rgb(*colors[i])
            cr.rectangle(x, y + i * line_h + (line_h - swatch) / 2, swatch, swatch)
            cr.fill()
            p.text(lay, x + swatch + 6, y + i * line_h + 2)
        return (
            (x0, y0, x1 - width - PAD, y1) if where == "right" else (x0 + width + PAD, y0, x1, y1)
        )
    total = sum(w + swatch + 18 for w, _h in sizes)
    x = max(x0, (x0 + x1) / 2 - total / 2)
    y = y1 - line_h if where == "bottom" else y0
    for i, (lay, (w, _h)) in enumerate(zip(layouts, sizes, strict=True)):
        if x + swatch > x1:
            break
        cr.set_source_rgb(*colors[i])
        cr.rectangle(x, y + (line_h - swatch) / 2, swatch, swatch)
        cr.fill()
        p.text(lay, x + swatch + 6, y + 2)
        x += w + swatch + 18
    return (
        (x0, y0, x1, y1 - line_h - PAD / 2)
        if where == "bottom"
        else (x0, y0 + line_h + PAD / 2, x1, y1)
    )


def _pie(p: _Painter, chart: Chart, data: ChartData, x0, y0, x1, y1) -> None:
    cr = p.cr
    values = [v if v is not None and v > 0 else 0.0 for v in data.series[0].values]
    total = sum(values)
    if total <= 0:
        return
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    radius = max(1.0, min(x1 - x0, y1 - y0) / 2 - 2)
    angle = -math.pi / 2
    for i, v in enumerate(values):
        if v <= 0:
            continue
        sweep = 2 * math.pi * v / total
        cr.move_to(cx, cy)
        cr.arc(cx, cy, radius, angle, angle + sweep)
        cr.close_path()
        cr.set_source_rgb(*slice_color(chart, i))
        cr.fill_preserve()
        cr.set_source_rgb(*p.bg)
        cr.set_line_width(1.5)
        cr.stroke()
        angle += sweep
    if chart.kind == "doughnut":
        cr.arc(cx, cy, radius * 0.5, 0, 2 * math.pi)
        cr.set_source_rgb(*p.bg)
        cr.fill()
    if not chart.data_labels:
        return
    # after the hole; mid-ring (doughnut) or ~2/3 radius, contrasting color
    at = 0.75 if chart.kind == "doughnut" else 0.65
    angle = -math.pi / 2
    for i, v in enumerate(values):
        if v <= 0:
            continue
        sweep = 2 * math.pi * v / total
        mid = angle + sweep / 2
        label = p.layout(f"{round(100 * v / total)} %")
        w, h = p.size(label)
        rgb = slice_color(chart, i)
        hex_color = color_conversion.rgb_hex(*rgb)
        text_rgb = (0, 0, 0) if contrast_text(hex_color) == "#000000" else (1, 1, 1)
        x = cx + math.cos(mid) * radius * at - w / 2
        y = cy + math.sin(mid) * radius * at - h / 2
        p.text(label, x, y, text_rgb)
        angle += sweep


def _stack(values: list[list], grouping: str, count: int) -> list[list[tuple[float, float]]]:
    """Per series and category: (start, end) of the bar/area along the value axis."""
    out = []
    positive, negative = [0.0] * count, [0.0] * count
    totals = [
        sum(abs(v[i]) for v in values if i < len(v) and v[i] is not None) for i in range(count)
    ]
    for series in values:
        spans = []
        for i in range(count):
            v = series[i] if i < len(series) and series[i] is not None else 0.0
            if grouping == "percent":
                v = 100 * v / totals[i] if totals[i] else 0.0
            if grouping == "clustered":
                spans.append((0.0, v))
            elif v >= 0:
                spans.append((positive[i], positive[i] + v))
                positive[i] += v
            else:
                spans.append((negative[i], negative[i] + v))
                negative[i] += v
        out.append(spans)
    return out


def _scaled_ticks(low: float, high: float, scale, count: int) -> list[float]:
    """Ticks for low..high, bounded by the axis' fixed min/max if set."""
    lo = scale.min if scale.min is not None else low
    hi = scale.max if scale.max is not None else high
    if hi <= lo:
        hi = lo + 1
    ticks = nice_ticks(lo, hi, count)
    if scale.min is not None:
        ticks = [scale.min] + [t for t in ticks if t > scale.min + 1e-12]
    if scale.max is not None:
        ticks = [t for t in ticks if t < scale.max - 1e-12] + [scale.max]
    return ticks if len(ticks) > 1 else [lo, hi]


def _value_label(p: _Painter, value: float, number_format: str, percent: bool) -> str:
    if percent:
        return f"{format_value(round(value), 'General', p.loc)} %"
    return format_value(value, number_format, p.loc)


def _bars_and_lines(p: _Painter, chart: Chart, data: ChartData, x0, y0, x1, y1) -> None:
    """Column, bar, line and area charts; type per series, optional secondary (right) axis."""
    cr = p.cr
    horizontal = chart.kind == "bar"
    n = len(data.series)
    own = [chart.series[i] if i < len(chart.series) else None for i in range(n)]
    kinds = [chart_series.series_kind(chart, s) if s is not None else chart.kind for s in own]
    second = [s is not None and chart_series.on_secondary(chart, s) for s in own]
    count = max(len(s.values) for s in data.series)
    present = [
        [i < len(s.values) and s.values[i] is not None for i in range(count)] for s in data.series
    ]
    # stacking within series of the same type on the same axis
    spans: list = [None] * n
    for key in {(k, a) for k, a in zip(kinds, second, strict=True)}:
        members = [i for i in range(n) if (kinds[i], second[i]) == key]
        stacked = _stack([data.series[i].values for i in members], chart.grouping, count)
        for i, sp in zip(members, stacked, strict=True):
            spans[i] = sp
    percent = chart.grouping == "percent"
    axes = {}  # False: primary (left/bottom), True: secondary (right)
    for axis in (False, True):
        members = [i for i in range(n) if second[i] == axis]
        if not members:
            continue
        ends = [v for i in members for span in spans[i] for v in span]
        low, high = min(ends + [0.0]), max(ends + [0.0])
        if chart.grouping == "clustered":
            numbers = [v for i in members for v in data.series[i].values if v is not None]
            low, high = fit_range(min(numbers), max(numbers)) if numbers else (0.0, 1.0)
        scale = chart.secondary_axis if axis else chart.value_axis
        number_format = scale.number_format or data.series[members[0]].number_format
        axes[axis] = (low, high, scale, number_format)
    # as many ticks as fit: labels need about 1.6 of their height (width for bars)
    low, high, scale, number_format = axes.get(False) or axes[True]
    sample = p.layout(_value_label(p, high, number_format, percent))
    sample_w, sample_h = p.size(sample)
    room = (x1 - x0) / (sample_w * 1.6 + 1) if horizontal else (y1 - y0) / (sample_h * 1.8 + 1)
    tick_count = max(2, min(8, int(room)))
    ticks, labels = {}, {}
    for axis, (lo_, hi_, sc, fmt) in axes.items():
        ticks[axis] = _scaled_ticks(lo_, hi_, sc, tick_count)
        labels[axis] = [p.layout(_value_label(p, t, fmt, percent)) for t in ticks[axis]]
    label_w = {a: max(p.size(lay)[0] for lay in labs) for a, labs in labels.items()}
    label_h = max(p.size(lay)[1] for labs in labels.values() for lay in labs)
    roomy = (x1 - x0) > 200 and (y1 - y0) > 120  # axis titles only with room left
    if chart.y_title and roomy:
        y_title = p.layout(chart.y_title, bold=True)
        tw, th = p.size(y_title)
        cr.save()
        cr.translate(x0, (y0 + y1) / 2 + tw / 2)
        cr.rotate(-math.pi / 2)
        p.text(y_title, 0, 0)
        cr.restore()
        x0 += th + 4
    if chart.x_title and roomy:
        x_title = p.layout(chart.x_title, bold=True, width=x1 - x0)
        tw, th = p.size(x_title)
        p.text(x_title, (x0 + x1) / 2 - tw / 2, y1 - th)
        y1 -= th + 4
    left_w = label_w.get(False, label_w.get(True, 0.0)) if False in axes else 0.0
    right_w = label_w.get(True, 0.0) if False in axes and True in axes else 0.0
    if False not in axes:  # only secondary series: their axis on the left
        left_w = label_w[True]
    # values left (bars: bottom), categories on the other axis. Room above the plot: half
    # the top value label, plus data labels above bars/points (bars: right of them)
    top = label_h / 2 + 6
    if chart.data_labels and not horizontal:
        top += label_h + 4
    if horizontal:
        cat_w = min(
            (x1 - x0) * 0.3, max(p.size(p.layout(c))[0] for c in data.categories[:count] or [""])
        )
        # half a value label right for the last tick's label
        lw = label_w.get(False, 0.0) or label_w.get(True, 0.0)
        right = max(label_w.values()) + 6 if chart.data_labels else lw / 2
        px0, py0, px1, py1 = x0 + cat_w + 6, y0 + top, x1 - right, y1 - label_h - 4
    else:
        px0, py0 = x0 + left_w + 6, y0 + top
        px1, py1 = x1 - (right_w + 6 if right_w else 0), y1 - label_h - 6
    if px1 - px0 < 10 or py1 - py0 < 10:
        return

    def value_pos(v: float, axis: bool = False) -> float:
        t = ticks[axis] if axis in ticks else ticks[not axis]
        lo, hi = t[0], t[-1]
        share = (v - lo) / (hi - lo) if hi != lo else 0.0
        return px0 + share * (px1 - px0) if horizontal else py1 - share * (py1 - py0)

    # grid lines (primary axis) and value labels of both axes
    cr.set_line_width(1)
    main = False if False in axes else True
    for axis in ticks:
        for t, lay in zip(ticks[axis], labels[axis], strict=True):
            pos = value_pos(t, axis)
            if axis == main:
                p.faint(0.15)
                if horizontal:
                    cr.move_to(round(pos) + 0.5, py0)
                    cr.line_to(round(pos) + 0.5, py1)
                else:
                    cr.move_to(px0, round(pos) + 0.5)
                    cr.line_to(px1, round(pos) + 0.5)
                cr.stroke()
            w, h = p.size(lay)
            if horizontal:
                p.text(lay, pos - w / 2, py1 + 4, _dim_color(p))
            elif axis == main:
                p.text(lay, px0 - 6 - w, pos - h / 2, _dim_color(p))
            else:
                p.text(lay, px1 + 6, pos - h / 2, _dim_color(p))
    # category labels
    band = ((py1 - py0) if horizontal else (px1 - px0)) / max(1, count)
    for i, name in enumerate(data.categories[:count]):
        center = (py0 if horizontal else px0) + band * (i + 0.5)
        if horizontal:
            lay = p.layout(name, width=cat_w)
            w, h = p.size(lay)
            p.text(lay, px0 - 6 - w, center - h / 2, _dim_color(p))
        else:
            lay = p.layout(name, width=max(8.0, band - 4))
            w, h = p.size(lay)
            p.text(lay, center - w / 2, py1 + 6, _dim_color(p))

    def zero(axis: bool) -> float:
        t = ticks[axis] if axis in ticks else ticks[not axis]
        if t[0] <= 0 <= t[-1]:
            return value_pos(0.0, axis)
        return value_pos(t[-1] if t[-1] < 0 else t[0], axis)

    def at(i: float, v: float, axis: bool) -> tuple[float, float]:
        """Point of category position i (0-based, center at i + 0.5) and value v."""
        along = (py0 if horizontal else px0) + band * (i + 0.5)
        pos = value_pos(v, axis)
        return (pos, along) if horizontal else (along, pos)

    cr.save()
    # clip values outside fixed axis bounds; data labels may use the room above (bars: right)
    above = label_h + 6 if chart.data_labels and not horizontal else 0
    beside = max(label_w.values()) + 6 if chart.data_labels and horizontal else 0
    cr.rectangle(px0, py0 - above, px1 - px0 + beside, py1 - py0 + above)
    cr.clip()
    # areas first, then columns/bars, then lines on top
    for si in reversed([i for i in range(n) if kinds[i] == "area"]):
        axis = second[si]
        points = [at(i, end, axis) for i, (_start, end) in enumerate(spans[si])]
        base = [
            at(i, start if chart.grouping != "clustered" else 0.0, axis)
            for i, (start, _end) in enumerate(spans[si])
        ]
        if chart.grouping == "clustered":
            base = [(x, zero(axis)) for x, _y in base]
        cr.move_to(*base[0])
        for pt in points:
            cr.line_to(*pt)
        for pt in reversed(base):
            cr.line_to(*pt)
        cr.close_path()
        cr.set_source_rgba(*series_color(chart, si), 0.75)
        cr.fill()
    bars = [i for i in range(n) if kinds[i] in ("column", "bar")]
    inner = band * 0.7
    clustered_bars = chart.grouping == "clustered"
    each = inner / max(1, len(bars)) if clustered_bars else inner
    for slot, si in enumerate(bars):
        axis = second[si]
        cr.set_source_rgb(*series_color(chart, si))
        for i, (start, end) in enumerate(spans[si]):
            if not present[si][i]:
                continue
            offset = band * 0.15 + (each * slot if clustered_bars else 0)
            a = zero(axis) if clustered_bars else value_pos(start, axis)
            b = value_pos(end, axis)
            if horizontal:
                cr.rectangle(min(a, b), py0 + band * i + offset, abs(b - a), each)
            else:
                cr.rectangle(px0 + band * i + offset, min(a, b), each, abs(b - a))
            cr.fill()
        if chart.data_labels:
            _bar_labels(
                p,
                chart,
                data,
                si,
                slot,
                spans[si],
                present[si],
                band,
                each,
                lambda v, a=axis: value_pos(v, a),
                (px0, py0),
                horizontal,
                percent,
            )
    for si in [i for i in range(n) if kinds[i] == "line"]:
        axis = second[si]
        points = [(*at(i, end, axis), present[si][i]) for i, (_start, end) in enumerate(spans[si])]
        cr.set_source_rgb(*series_color(chart, si))
        cr.set_line_width(2.5)
        drawing = False
        for x, y, ok in points:
            if not ok:
                drawing = False  # a gap
                continue
            cr.line_to(x, y) if drawing else cr.move_to(x, y)
            drawing = True
        cr.stroke()
        for x, y, ok in points:
            if ok:
                cr.arc(x, y, 3.5, 0, 2 * math.pi)
                cr.fill()
        if chart.data_labels:
            for (x, y, ok), v in zip(points, data.series[si].values, strict=False):
                if ok and v is not None:
                    lay = p.layout(_value_label(p, v, data.series[si].number_format, False))
                    w, h = p.size(lay)
                    p.text(lay, x - w / 2, y - h - 4)
    # trend lines: through the series' values, x = 1, 2, … per category
    for si in range(n):
        s = own[si]
        if s is None or not s.trendline:
            continue
        values = data.series[si].values
        xs = [float(i + 1) for i in range(len(values))]
        pts = regression.trend_points(s.trendline, s.trend_order, xs, values, 1.0, float(count))
        _trend_line(cr, [at(x - 1, y, second[si]) for x, y in pts], series_color(chart, si))
    cr.restore()


def _trend_line(cr, points: list, rgb) -> None:
    if len(points) < 2:
        return
    cr.save()
    cr.set_source_rgb(*rgb)
    cr.set_line_width(1.5)
    cr.set_dash([5.0, 3.0])
    cr.move_to(*points[0])
    for pt in points[1:]:
        cr.line_to(*pt)
    cr.stroke()
    cr.restore()


def _bar_labels(
    p, chart, data, si, slot, spans, present, band, each, value_pos, origin, horizontal, percent
):
    px0, py0 = origin
    for i, (start, end) in enumerate(spans):
        if not present[i]:
            continue
        v = data.series[si].values[i]
        text = _value_label(
            p,
            end - start if chart.grouping != "clustered" else v,
            data.series[si].number_format,
            percent,
        )
        lay = p.layout(text)
        w, h = p.size(lay)
        offset = band * 0.15 + (each * slot if chart.grouping == "clustered" else 0)
        if horizontal:
            p.text(lay, value_pos(end) + 3, py0 + band * i + offset + (each - h) / 2)
        else:
            p.text(lay, px0 + band * i + offset + (each - w) / 2, value_pos(end) - h - 2)


def _scatter(p: _Painter, chart: Chart, data: ChartData, x0, y0, x1, y1) -> None:
    cr = p.cr
    count = max(len(s.values) for s in data.series)
    xs = (
        data.x_values
        if data.x_values and any(v is not None for v in data.x_values)
        else [float(i + 1) for i in range(count)]
    )
    points = [
        [
            (xs[i], v)
            for i, v in enumerate(s.values)
            if v is not None and i < len(xs) and xs[i] is not None
        ]
        for s in data.series
    ]
    all_x = [x for pts in points for x, _y in pts] or [0.0, 1.0]
    all_y = [y for pts in points for _x, y in pts] or [0.0, 1.0]
    xt = _scaled_ticks(min(all_x), max(all_x), chart.x_axis, 5)
    yt = _scaled_ticks(min(all_y), max(all_y), chart.value_axis, 5)
    number_format = chart.value_axis.number_format or data.series[0].number_format
    ylabels = [p.layout(format_value(t, number_format, p.loc)) for t in yt]
    x_format = chart.x_axis.number_format or "General"
    xlabels = [p.layout(format_value(t, x_format, p.loc)) for t in xt]
    label_w = max(p.size(lay)[0] for lay in ylabels)
    label_h = max(p.size(lay)[1] for lay in xlabels)
    px0, py0, px1, py1 = x0 + label_w + 6, y0 + label_h / 2 + 6, x1, y1 - label_h - 6
    if px1 - px0 < 10 or py1 - py0 < 10:
        return

    def pos(x: float, y: float) -> tuple[float, float]:
        sx = (x - xt[0]) / (xt[-1] - xt[0]) if xt[-1] != xt[0] else 0.5
        sy = (y - yt[0]) / (yt[-1] - yt[0]) if yt[-1] != yt[0] else 0.5
        return px0 + sx * (px1 - px0), py1 - sy * (py1 - py0)

    cr.set_line_width(1)
    for t, lay in zip(yt, ylabels, strict=True):
        _x, y = pos(xt[0], t)
        p.faint(0.15)
        cr.move_to(px0, round(y) + 0.5)
        cr.line_to(px1, round(y) + 0.5)
        cr.stroke()
        w, h = p.size(lay)
        p.text(lay, px0 - 6 - w, y - h / 2, _dim_color(p))
    for t, lay in zip(xt, xlabels, strict=True):
        x, _y = pos(t, yt[0])
        w, _h = p.size(lay)
        p.text(lay, x - w / 2, py1 + 6, _dim_color(p))
    cr.save()
    cr.rectangle(px0, py0, px1 - px0, py1 - py0)
    cr.clip()  # fixed axis bounds may cut points off
    for si, pts in enumerate(points):
        cr.set_source_rgb(*series_color(chart, si))
        for x, y in pts:
            cx, cy = pos(x, y)
            cr.arc(cx, cy, 4, 0, 2 * math.pi)
            cr.fill()
        own = chart.series[si] if si < len(chart.series) else None
        if own is not None and own.trendline and pts:
            xs_, ys_ = [x for x, _y in pts], [y for _x, y in pts]
            trend = regression.trend_points(own.trendline, own.trend_order, xs_, ys_, xt[0], xt[-1])
            _trend_line(cr, [pos(x, y) for x, y in trend], series_color(chart, si))
    cr.restore()


def _dim_color(p: _Painter):
    return tuple(f * 0.7 + b * 0.3 for f, b in zip(p.fg, p.bg, strict=True))
