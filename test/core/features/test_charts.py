"""Chart model (core.charts): series from a range, values, references that
follow structure changes, the native file format."""

from exqui.core.editing.commands import InsertLines, RenameSheet, SetCells, SetDrawings
from exqui.core.features import charts, drawings
from exqui.core.features.drawings import Drawing
from exqui.core.formula import to_formula
from exqui.core.model.address import Axis, Range
from exqui.core.model.sheet import DEFAULT_STYLE
from helpers import make, reload_native, reload_xlsx

R = Range.parse
DATA = {
    "A1": "Month", "B1": "Rent", "C1": "Food",
    "A2": "Jan", "B2": "900", "C2": "250",
    "A3": "Feb", "B3": "900", "C3": "260",
    "A4": "Mar", "B4": "950", "C4": "x",
}  # fmt: skip


def texts(chart):
    return [
        (to_formula(s.values)[1:], s.name and to_formula(s.name)[1:],
         s.categories and to_formula(s.categories)[1:])
        for s in chart.series
    ]  # fmt: skip


def test_series_from_a_range():
    _wb, sheet = make(DATA)
    chart = charts.from_range(sheet, R("A1:C4"))
    assert texts(chart) == [
        ("Sheet1!$B$2:$B$4", "Sheet1!$B$1", "Sheet1!$A$2:$A$4"),
        ("Sheet1!$C$2:$C$4", "Sheet1!$C$1", "Sheet1!$A$2:$A$4"),
    ]
    assert charts.source(chart) == ("Sheet1", R("A1:C4"), True)
    by_rows = charts.from_range(sheet, R("A1:C4"), by_columns=False)
    assert texts(by_rows)[0] == ("Sheet1!$B$2:$C$2", "Sheet1!$A$2", "Sheet1!$B$1:$C$1")
    plain = charts.from_range(sheet, R("B2:C4"))  # numbers only: no names, no categories
    assert texts(plain) == [("Sheet1!$B$2:$B$4", None, None), ("Sheet1!$C$2:$C$4", None, None)]


def test_data():
    wb, sheet = make(DATA)
    shown = charts.data(wb, sheet, charts.from_range(sheet, R("A1:C4")))
    assert shown.categories == ["Jan", "Feb", "Mar"]
    assert [s.name for s in shown.series] == ["Rent", "Food"]
    assert shown.series[1].values == [250.0, 260.0, None]  # text is a gap
    plain = charts.data(wb, sheet, charts.from_range(sheet, R("B2:B4")))
    assert plain.categories == ["1", "2", "3"] and plain.series[0].name == "Series 1"
    wb.execute(SetCells(sheet, {(1, 1): ("1000", DEFAULT_STYLE)}))
    assert charts.data(wb, sheet, charts.from_range(sheet, R("A1:C4"))).series[0].values[0] == 1000


def test_data_skips_hidden_lines():
    wb, sheet = make(DATA)
    chart = charts.from_range(sheet, R("A1:C4"))
    sheet.rows.hidden = {2}  # Feb
    sheet.cols.hidden = {1}  # Rent, incl. its name cell
    shown = charts.data(wb, sheet, chart)
    assert shown.categories == ["Jan", "Mar"]
    assert shown.series[0].name == "Rent" and shown.series[0].values == []
    assert shown.series[1].values == [250.0, None]
    sheet.rows.set_filtered({1})  # Jan
    assert charts.data(wb, sheet, chart).categories == ["Mar"]


def test_references_follow_the_sheet():
    wb, sheet = make(DATA)
    chart = charts.from_range(sheet, R("A1:C4"))
    anchor = drawings.anchored(sheet, 400, 0, 300, 200)
    wb.execute(SetDrawings(sheet, [Drawing(anchor, chart=chart)]))
    wb.execute(InsertLines(sheet, Axis.ROW, 0, 2))
    wb.execute(RenameSheet(sheet, "Budget"))
    moved = sheet.drawings[0].chart
    assert texts(moved)[0] == ("Budget!$B$4:$B$6", "Budget!$B$3", "Budget!$A$4:$A$6")
    assert charts.data(wb, sheet, moved).series[0].values == [900.0, 900.0, 950.0]
    wb.undo()
    wb.undo()
    assert texts(sheet.drawings[0].chart)[0][0] == "Sheet1!$B$2:$B$4"


def test_native_roundtrip(tmp_path):
    wb, sheet = make(DATA)
    chart = charts.from_range(sheet, R("A1:C4"), kind="line")
    chart = charts.replace(chart, title="Costs", legend="bottom", grouping="stacked")
    named = charts.replace(
        chart, series=(charts.Series(chart.series[0].values, charts.String("Fixed")),)
    )
    wb.execute(
        SetDrawings(
            sheet,
            [
                Drawing(drawings.anchored(sheet, 400, 0, 300, 200), chart=chart, name="Chart 1"),
                Drawing(drawings.anchored(sheet, 400, 220, 300, 200), chart=named),
            ],
        )
    )
    back = reload_native(wb, tmp_path).sheets[0].drawings
    assert [d.chart for d in back] == [chart, named] and back[0].name == "Chart 1"


def chart_sheet_book():
    from exqui.core.editing.commands import AddSheet
    from exqui.core.model.sheet import Sheet

    wb, data = make(DATA)
    sheet = Sheet("Chart1")
    sheet.chart = charts.replace(charts.from_range(data, R("A1:C4")), title="Costs")
    wb.execute(AddSheet(sheet, 1))
    return wb, data, sheet


def test_chart_sheet_follows_its_data_and_undo():
    from exqui.core.editing.commands import DeleteLines

    wb, data, sheet = chart_sheet_book()
    wb.execute(InsertLines(data, Axis.ROW, 0, 1))
    assert texts(sheet.chart)[0][0] == "Sheet1!$B$3:$B$5"
    wb.execute(RenameSheet(data, "Data"))
    assert texts(sheet.chart)[0][0] == "Data!$B$3:$B$5"
    wb.execute(DeleteLines(data, Axis.COL, 1, 1))  # the Rent column: its series breaks
    assert to_formula(sheet.chart.series[0].values) == "=#REF!"
    wb.undo()  # the snapshot brings the chart sheet's series back
    assert texts(sheet.chart)[0][0] == "Data!$B$3:$B$5"
    assert charts.data(wb, sheet, sheet.chart).series[0].values == [900.0, 900.0, 950.0]


def test_chart_sheet_files(tmp_path):
    from exqui.core.editing.commands import AddSheet
    from exqui.core.model.sheet import Sheet

    wb, _data, sheet = chart_sheet_book()
    wb.execute(AddSheet(Sheet("Notes"), 2))
    back = reload_native(wb, tmp_path)
    assert [s.name for s in back.sheets] == ["Sheet1", "Chart1", "Notes"]
    assert back.sheets[1].chart == sheet.chart and not back.sheets[1].cells
    again, report = reload_xlsx(wb, tmp_path)
    assert [s.name for s in again.sheets] == ["Sheet1", "Chart1", "Notes"]  # order kept
    assert again.sheets[1].chart == sheet.chart and again.sheets[0].chart is None
    assert not report


def test_references_to_a_chart_sheet_give_ref():
    from exqui.core.model.values import CellError

    wb, data, _sheet = chart_sheet_book()
    wb.execute(
        SetCells(
            data,
            {
                (9, 0): ("=Chart1!A1", DEFAULT_STYLE),
                (9, 1): ("=SUM(Chart1!A1:B2)", DEFAULT_STYLE),
                (9, 2): ('=INDIRECT("Chart1!A1")', DEFAULT_STYLE),
                (9, 3): ("=SUM(Sheet1:Chart1!B2)", DEFAULT_STYLE),  # the chart sheet is skipped
            },
        )
    )
    assert [data.value(9, c) for c in range(3)] == [CellError("#REF!")] * 3
    assert data.value(9, 3) == 900


def test_trend_points():
    import math

    xs = [1, 2, 3, 4, 5]
    line = charts.trend_points("linear", 2, xs, [3, 5, 7, 9, 11], 1, 5, samples=4)
    assert [round(y, 9) for _x, y in line] == [3, 5, 7, 9, 11]
    exp = charts.trend_points("exponential", 2, xs, [math.e**x for x in xs], 1, 5, samples=4)
    assert all(abs(y - math.e**x) < 1e-9 for x, y in exp)
    log = charts.trend_points("logarithmic", 2, xs, [2 + 3 * math.log(x) for x in xs], 1, 5, 4)
    assert all(abs(y - (2 + 3 * math.log(x))) < 1e-9 for x, y in log)
    power = charts.trend_points("power", 2, xs, [2 * x**1.5 for x in xs], 1, 5, samples=4)
    assert all(abs(y - 2 * x**1.5) < 1e-9 for x, y in power)
    poly = charts.trend_points("polynomial", 2, xs, [x * x - x for x in xs], 1, 5, samples=4)
    assert all(abs(y - (x * x - x)) < 1e-6 for x, y in poly)
    avg = charts.trend_points("moving_average", 2, xs, [1, 3, 5, None, 9], 1, 5)
    assert avg == [(2.0, 2.0), (3.0, 4.0), (5.0, 7.0)]  # gaps are skipped
    assert charts.trend_points("exponential", 2, xs, [-1, -2, 0, -3, -4], 1, 5) == []
    assert charts.trend_points("linear", 2, [1], [2], 1, 1) == []


def test_axis_and_series_options_roundtrip(tmp_path):
    from dataclasses import replace

    _wb, sheet = make(DATA)
    chart = charts.from_range(sheet, R("A1:C4"))
    s0, s1 = chart.series
    chart = replace(
        chart,
        value_axis=charts.AxisScale(0, 1000, "0.0"),
        secondary_axis=charts.AxisScale(None, 300),
        series=(
            replace(s0, trendline="polynomial", trend_order=3),
            replace(s1, secondary=True, kind="line"),
        ),
    )
    assert charts.from_dict(charts.to_dict(chart)) == chart
    assert charts.series_kind(chart, chart.series[1]) == "line" and charts.has_secondary(chart)
    assert charts.series_kind(replace(chart, kind="pie"), chart.series[1]) == "pie"


def test_parse_reference():
    assert charts.parse_reference("  ") is None
    assert charts.parse_reference("=SUM(A1:A3)") is False
    assert charts.parse_reference("[Other.xlsx]Sheet1!A1") is False
    assert charts.parse_reference("Jan:Mar!A1") is False  # 3D span
    tree = charts.parse_reference("=B2:B4", "Data")
    assert tree.sheet == "Data" and tree.range == R("B2:B4")
    assert charts.parse_reference("Other!A1", "Data").sheet == "Other"
    assert charts.parse_reference("A1").sheet is None  # no default sheet
