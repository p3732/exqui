import math

import pytest
from exqui.core.formula import ParseError, parse_formula, to_formula
from exqui.core.model.address import Range, cell_name, col_index, col_name, parse_cell
from exqui.core.model.values import CIRC, DIV0, NA, NAME, REF, VALUE
from helpers import make, put, raw, val


def test_addresses():
    assert col_name(0) == "A" and col_name(25) == "Z" and col_name(26) == "AA"
    assert col_name(16383) == "XFD"
    for i in (0, 25, 26, 701, 702, 16383):
        assert col_index(col_name(i)) == i
    assert parse_cell("$B$3") == (2, 1)
    assert cell_name(2, 1) == "B3"
    assert Range.parse("C3:A1") == Range(0, 0, 2, 2)
    with pytest.raises(ValueError):
        parse_cell("A0")


@pytest.mark.parametrize("src", [
    "=1+2*3", "=(1+2)*3", "=-A1^2", "=SUM(A1:B3,Sheet2!C4)", "='My Sheet'!$A$1",
    "=IF(A1>=10,\"big\",\"small\")", "=A:A", "=$1:$3", "=50%", "=A1&\" \"&B1",
    "=IF(A1,,1)", "=2^3^2", "=1-(2-3)", "=#REF!+1", "=TRUE", "=SUM()",
])  # fmt: skip
def test_roundtrip(src):
    assert to_formula(parse_formula(src)) == src


@pytest.mark.parametrize("src", ["=1+", "=SUM(1", "=(1", '="abc', "=1 2", "='x'", "=A1:"])
def test_parse_errors(src):
    with pytest.raises(ParseError):
        parse_formula(src)


@pytest.mark.parametrize("formula,expected", [
    ("=1+2*3", 7), ("=(1+2)*3", 9), ("=-2^2", 4), ("=2^3^2", 64), ("=10/4", 2.5),
    ("=50%", 0.5), ("=\"a\"&1&TRUE", "a1TRUE"), ("=1/0", DIV0), ("=1<2", True),
    ("=\"abc\"=\"ABC\"", True), ("=\"a\"<1", False), ("=TRUE>1", True),
    ("=FOO(1)", NAME), ("=x", NAME), ("=\"x\"+1", VALUE), ("=\"3\"+1", 4),
    ("=ROUND(2.675,2)", 2.68), ("=ROUND(-1.5,0)", -2), ("=ROUNDUP(1.21,1)", 1.3),
    ("=ROUNDDOWN(-1.29,1)", -1.2), ("=MOD(-3,2)", 1), ("=INT(-1.5)", -2),
    ("=SQRT(-1)", math.nan), ("=IF(1>2,1)", False), ("=IF(TRUE,1,1/0)", 1),
    ("=IFERROR(1/0,\"x\")", "x"), ("=AND(TRUE,1)", True), ("=OR(FALSE,0)", False),
    ("=NOT(0)", True), ("=CHOOSE(2,\"a\",\"b\")", "b"), ("=LEN(\"hello\")", 5),
    ("=LEFT(\"hello\",2)", "he"), ("=RIGHT(\"hello\",3)", "llo"), ("=MID(\"hello\",2,3)", "ell"),
    ("=UPPER(\"aB\")", "AB"), ("=TRIM(\"  a   b \")", "a b"), ("=FIND(\"l\",\"hello\")", 3),
    ("=SEARCH(\"L*O\",\"hello\")", 3), ("=SUBSTITUTE(\"aaa\",\"a\",\"b\",2)", "aba"),
    ("=VALUE(\"12%\")", 0.12), ("=TEXT(0.5,\"0.0%\")", "50.0%"), ("=PROPER(\"hello wORLD\")", "Hello World"),
    ("=DATE(2024,13,1)", 45658), ("=YEAR(45658)", 2025), ("=MONTH(DATE(2024,2,30))", 3),
    ("=WEEKDAY(DATE(2026,11,26))", 5), ("=TIME(12,0,0)", 0.5), ("=ISERROR(1/0)", True),
    ("=ISNA(NA())", True), ("=POWER(2,10)", 1024), ("=TEXTJOIN(\"-\",TRUE,\"a\",\"\",\"b\")", "a-b"),
])  # fmt: skip
def test_scalar_formulas(formula, expected):
    _wb, sheet = make({"Z99": formula})
    got = val(sheet, "Z99")
    if isinstance(expected, float) and math.isnan(expected):
        assert str(got) == "#NUM!"
    elif isinstance(expected, (int, float)) and not isinstance(expected, bool):
        assert got == pytest.approx(expected)
    else:
        assert got == expected


def test_references_and_aggregates():
    _wb, sheet = make({
        "A1": "1", "A2": "2", "A3": "3", "A4": "text", "A5": "TRUE",
        "B1": "=SUM(A1:A5)", "B2": "=AVERAGE(A1:A3)", "B3": "=COUNT(A1:A5)",
        "B4": "=COUNTA(A1:A5)", "B5": "=MAX(A:A)", "B6": "=SUM(A1,\"5\",TRUE)",
        "B7": "=A4+1", "B8": "=COUNTBLANK(A1:A10)", "B9": "=MEDIAN(A1:A3)",
        "B10": "=A99", "B11": "=@A1:A3",
    })  # fmt: skip
    assert val(sheet, "B1") == 6
    assert val(sheet, "B2") == 2
    assert val(sheet, "B3") == 3
    assert val(sheet, "B4") == 5
    assert val(sheet, "B5") == 3
    assert val(sheet, "B6") == 7
    assert val(sheet, "B7") is VALUE
    assert val(sheet, "B8") == 5
    assert val(sheet, "B9") == 2
    assert val(sheet, "B10") == 0
    assert val(sheet, "B11") is VALUE  # row 11 does not intersect A1:A3


def test_implicit_intersection():
    # @ (and legacy formulas from xlsx files): the value in the same row/column
    _wb, sheet = make({"A1": "1", "A2": "2", "A3": "3", "B2": "=@A1:A3*10", "B5": "=@A1:A3"})
    assert val(sheet, "B2") == 20
    assert val(sheet, "B5") is VALUE


def test_conditional_functions():
    _wb, sheet = make({
        "A1": "apple", "A2": "banana", "A3": "apricot", "A4": "", "A5": "5",
        "B1": "1", "B2": "2", "B3": "3", "B5": "10",
        "C1": '=COUNTIF(A1:A5,"ap*")', "C2": '=SUMIF(A1:A5,"ap*",B1:B5)',
        "C3": '=COUNTIF(A1:A5,">4")', "C4": '=AVERAGEIF(B1:B5,">1")',
        "C5": '=COUNTIF(A1:A5,"")', "C6": '=COUNTIF(A1:A5,"<>apple")',
    })  # fmt: skip
    assert val(sheet, "C1") == 2
    assert val(sheet, "C2") == 4
    assert val(sheet, "C3") == 1
    assert val(sheet, "C4") == 5
    assert val(sheet, "C5") == 1
    assert val(sheet, "C6") == 4


def test_lookup_functions():
    _wb, sheet = make({
        "A1": "1", "A2": "5", "A3": "10", "B1": "one", "B2": "five", "B3": "ten",
        "C1": "=VLOOKUP(5,A1:B3,2,FALSE)", "C2": "=VLOOKUP(7,A1:B3,2)",
        "C3": "=VLOOKUP(99,A1:B3,2,FALSE)", "C4": "=MATCH(10,A1:A3,0)",
        "C5": "=INDEX(A1:B3,3,2)", "C6": '=MATCH("FIVE",B1:B3,0)',
        "C7": "=HLOOKUP(\"five\",B2:B3,2,FALSE)", "C8": "=ROWS(A1:B3)+COLUMNS(A1:B3)",
        "C9": "=ROW()+COLUMN(B7)", "C10": "=VLOOKUP(1,A1:B3,3,FALSE)",
    })  # fmt: skip
    assert val(sheet, "C1") == "five"
    assert val(sheet, "C2") == "five"
    assert val(sheet, "C3") is NA
    assert val(sheet, "C4") == 3
    assert val(sheet, "C5") == "ten"
    assert val(sheet, "C6") == 2
    assert val(sheet, "C7") == "ten"
    assert val(sheet, "C8") == 5
    assert val(sheet, "C9") == 11
    assert val(sheet, "C10") is REF


def test_cycles_and_recovery():
    wb, sheet = make({"A1": "=B1", "B1": "=A1", "C1": "=A1+1", "D1": "=D1"})
    assert val(sheet, "A1") is CIRC and val(sheet, "B1") is CIRC
    assert val(sheet, "C1") is CIRC  # error propagates
    assert val(sheet, "D1") is CIRC
    make({"B1": "5"}, wb)
    assert val(sheet, "A1") == 5 and val(sheet, "C1") == 6


def test_cross_sheet_and_rename():
    from exqui.core.editing.commands import AddSheet, RemoveSheet, RenameSheet
    from exqui.core.model.sheet import Sheet

    wb, sheet = make({})
    data = Sheet("Data")
    wb.execute(AddSheet(data, 1))
    make({"A1": "=Data!B2*2", "A2": "='Data'!B2:B3"}, wb)
    from exqui.core.editing.commands import SetCells
    from exqui.core.model.sheet import DEFAULT_STYLE

    wb.execute(SetCells(data, {(1, 1): ("21", DEFAULT_STYLE)}))
    assert val(sheet, "A1") == 42
    wb.execute(RenameSheet(data, "My Data"))
    assert sheet.raw(0, 0) == "='My Data'!B2*2"
    assert val(sheet, "A1") == 42
    wb.execute(RemoveSheet(data))
    assert val(sheet, "A1") is REF
    wb.undo()
    assert val(sheet, "A1") == 42
    wb.undo()
    assert sheet.raw(0, 0) == "=Data!B2*2"


def test_recalc_chain_and_volatile():
    cells = {"A1": "1"}
    for i in range(2, 501):
        cells[f"A{i}"] = f"=A{i - 1}+1"
    wb, sheet = make(cells)
    assert val(sheet, "A500") == 500
    make({"A1": "10"}, wb)
    assert val(sheet, "A500") == 509
    make({"B1": "=RAND()"}, wb)
    assert wb.calc.volatile


def test_ifs_lookup_rank_and_date_functions():
    _wb, sheet = make({
        "A1": "east", "A2": "west", "A3": "east", "A4": "east",
        "B1": "10", "B2": "20", "B3": "30", "B4": "40",
        "C1": "x", "C2": "x", "C3": "y", "C4": "x",
        "E1": '=COUNTIFS(A1:A4,"east",C1:C4,"x")',
        "E2": '=SUMIFS(B1:B4,A1:A4,"east",C1:C4,"x")',
        "E3": '=AVERAGEIFS(B1:B4,A1:A4,"east")',
        "E4": '=MAXIFS(B1:B4,C1:C4,"x")', "E5": '=MINIFS(B1:B4,A1:A4,"east")',
        "E6": '=IFS(B1>15,"big",B1>5,"mid")', "E7": '=SWITCH(A2,"east",1,"west",2,0)',
        "E8": '=XLOOKUP("west",A1:A4,B1:B4)', "E9": '=XLOOKUP("north",A1:A4,B1:B4,"none")',
        "E10": '=XLOOKUP(25,B1:B4,A1:A4,,-1)', "E11": '=XLOOKUP("east",A1:A4,B1:B4,,0,-1)',
        "E12": "=SUMPRODUCT(B1:B4,B1:B4)", "E13": "=LARGE(B1:B4,2)", "E14": "=SMALL(B1:B4,1)",
        "E15": "=RANK(30,B1:B4)", "E16": "=CEILING(4.2,0.5)", "E17": "=FLOOR(-4.2,-1)",
        "E18": "=EDATE(DATE(2024,1,31),1)", "E19": "=EOMONTH(DATE(2024,1,15),1)",
        "E20": "=NETWORKDAYS(DATE(2026,11,23),DATE(2026,11,29))",
        "E21": "=WORKDAY(DATE(2026,11,27),1)", "E22": "=DAYS(DATE(2026,12,24),DATE(2026,11,24))",
        "E23": "=RANK.EQ(10,B1:B4,1)", "E24": '=SWITCH(9,1,"a")',
    })  # fmt: skip
    import datetime as dt

    from exqui.core import dates

    expected = {
        "E1": 2, "E2": 50, "E3": 80 / 3, "E4": 40, "E5": 10, "E6": "mid", "E7": 2, "E8": 20,
        "E9": "none", "E10": "west", "E11": 40, "E12": 3000, "E13": 30, "E14": 10, "E15": 2,
        "E16": 4.5, "E17": -4,   # negative significance rounds toward zero
        "E18": dates.to_serial(dt.date(2024, 2, 29)),
        "E19": dates.to_serial(dt.date(2024, 2, 29)), "E20": 5,
        "E21": dates.to_serial(dt.date(2026, 11, 30)), "E22": 30, "E23": 1,
    }  # fmt: skip
    for name, want in expected.items():
        got = val(sheet, name)
        assert got == (pytest.approx(want) if isinstance(want, float) else want), name
    assert val(sheet, "E24") is NA


@pytest.mark.parametrize("src", [
    "={1,2,3}", "={1,2;3,4}", '={"a",TRUE;#N/A,-1.5}', "=SUM(Jan:Mar!A1)", "='Q 1:Q 3'!A1:B2",
    "=SUM(A1:C3 B2:D4)", "=SUM((A1,C3:D4))", "=A1:B2 B2", "=SUM((A1,B2),C3)",
])  # fmt: skip
def test_roundtrip_arrays_3d_and_unions(src):
    assert to_formula(parse_formula(src)) == src


def test_localized_array_constant():
    from exqui.core.presentation.localization import NumberLocale

    de = NumberLocale(",", ".", "dmy", ".")
    tree = parse_formula("=SUMME({1,5.2;3.4})".replace("SUMME", "SUM"), de)
    assert to_formula(tree) == "=SUM({1.5,2;3,4})"
    assert to_formula(tree, de) == "=SUM({1,5.2;3.4})"


@pytest.mark.parametrize("src", ["={1,2;3}", "={A1}", "=(1,2)", "={1+2}"])
def test_array_and_union_parse_errors(src):
    with pytest.raises(ParseError):
        parse_formula(src)


def test_arrays_3d_union_intersection():
    from exqui.core.editing.commands import AddSheet, InsertLines, SetCells
    from exqui.core.model.sheet import DEFAULT_STYLE, Sheet

    wb, jan = make({})
    from exqui.core.editing.commands import RenameSheet

    wb.execute(RenameSheet(jan, "Jan"))
    feb, mar = Sheet("Feb"), Sheet("Mar")
    wb.execute(AddSheet(feb, 1))
    wb.execute(AddSheet(mar, 2))
    for i, s in enumerate((jan, feb, mar)):
        wb.execute(
            SetCells(
                s, {(0, 0): (str(10 * (i + 1)), DEFAULT_STYLE), (1, 0): (str(i + 1), DEFAULT_STYLE)}
            )
        )
    summary = Sheet("Summary")
    wb.execute(AddSheet(summary, 3))
    cells = {
        "A1": "=SUM(Jan:Mar!A1)", "A2": "=AVERAGE(Jan:Mar!A1:A2)", "A3": "=COUNT(Jan:Mar!A1:A2)",
        "A4": "=Jan:Mar!A1", "A5": "=SUM({1,2;3,4})", "A6": "=VLOOKUP(2,{1,\"a\";2,\"b\"},2,FALSE)",
        "A7": "=MAX({5,9,2})", "A8": "=INDEX({10,20;30,40},2,1)", "A9": "={7,8}",
        "B1": "1", "C1": "2", "B2": "3", "C2": "4", "D1": "5", "D2": "6",
        "A10": "=SUM(B1:C2 C1:D2)", "A11": "=B1:C2 C2", "A12": "=SUM((B1,C1:D1))",
        "A13": "=B1 D2", "A14": "=COUNT((B1,C1),D1:D2)",
    }  # fmt: skip
    put(wb, summary, cells)
    v = lambda n: val(summary, n)  # noqa: E731
    assert v("A1") == 60 and v("A2") == pytest.approx(66 / 6) and v("A3") == 6
    assert v("A4") is VALUE
    assert v("A5") == 10 and v("A6") == "b" and v("A7") == 9 and v("A8") == 30 and v("A9") == 7
    assert v("A10") == 6 and v("A11") == 4 and v("A12") == 8
    assert str(v("A13")) == "#NULL!" and v("A14") == 4
    # 3D dependencies are tracked on every sheet of the span
    wb.execute(SetCells(feb, {(0, 0): ("100", DEFAULT_STYLE)}))
    assert v("A1") == 140
    # renaming an end sheet rewrites the reference
    wb.execute(RenameSheet(mar, "March"))
    assert summary.raw(0, 0) == "=SUM(Jan:March!A1)" and v("A1") == 140
    # 3D references are not shifted by row insertion (documented limitation)
    wb.execute(InsertLines(jan, "row", 0, 1))
    assert summary.raw(0, 0) == "=SUM(Jan:March!A1)"


def test_array_arithmetic():
    _wb, sheet = make({
        "A1": "1", "A2": "2", "A3": "3", "B1": "10", "B2": "20", "B3": "30",
        "C1": "x", "C2": "y", "C3": "x",
        "D1": "=SUM(A1:A3*B1:B3)", "D2": "=SUMPRODUCT((C1:C3=\"x\")*B1:B3)",
        "D3": "=SUM(IF(A1:A3>1,B1:B3))", "D4": "=SUM({1,2,3}*2)", "D5": "=SUM(A1:A3*{1;0;1})",
        "D6": "=MAX(-A1:A3)", "D7": "=SUM(A1:A3/{1;0;1})", "D8": "=COUNT(IF(C1:C3=\"x\",1,\"\"))",
        "D9": "=SUM((A1:A3>1)*1)", "D10": "=SUM(A1:A2*B1:B3)",
        "E2": "=A1:A3*10",                       # spills (dynamic arrays)
    })  # fmt: skip
    assert val(sheet, "D1") == 140 and val(sheet, "D2") == 40 and val(sheet, "D3") == 50
    assert val(sheet, "D4") == 12 and val(sheet, "D5") == 4 and val(sheet, "D6") == -1
    assert str(val(sheet, "D7")) == "#DIV/0!" and val(sheet, "D8") == 2 and val(sheet, "D9") == 2
    assert val(sheet, "D10") is NA  # sizes differ: missing elements are #N/A
    assert val(sheet, "E2") == 10 and val(sheet, "E4") == 30


def test_let_indirect_offset_and_more():
    wb, sheet = make({
        "A1": "5", "A2": "7", "A3": "9", "B1": "A2",
        "C1": "=LET(x,A1*2,y,3,x+y)", "C2": "=INDIRECT(B1)", "C3": "=SUM(INDIRECT(\"A1:A3\"))",
        "C4": "=SUM(OFFSET(A1,1,0,2,1))", "C5": "=OFFSET(A1,2,0)", "C6": "=INDIRECT(\"nonsense!!\")",
        "C7": '=TEXTBEFORE("a-b-c","-")', "C8": '=TEXTAFTER("a-b-c","-",-1)',
        "C9": '=TEXTAFTER("abc","x",1,0,0,"none")', "C10": "=MROUND(7,3)", "C11": "=QUOTIENT(-7,2)",
        "C12": "=ISEVEN(4)", "C13": "=ISODD(4)", "C14": '=EXACT("a","A")', "C15": "=CHAR(65)&CODE(\"a\")",
        "C16": "=N(TRUE)+N(\"x\")", "C17": '=T(1)&T("ok")', "C18": '=DATEVALUE("2026-11-27")',
        "C19": '=TIMEVALUE("18:00")', "C20": "=DATEDIF(DATE(2020,5,15),DATE(2026,11,27),\"Y\")",
        "C21": "=DATEDIF(DATE(2020,5,15),DATE(2026,11,27),\"YM\")",
        "C22": "=DATEDIF(DATE(2020,5,15),DATE(2026,11,27),\"MD\")",
        "C23": '=HYPERLINK("https://example.org","site")', "C24": '=CLEAN("a"&CHAR(9)&"b")',
    })  # fmt: skip
    from exqui.core.model.values import REF

    expect = {"C1": 13, "C2": 7, "C3": 21, "C4": 16, "C5": 9, "C7": "a", "C8": "c", "C9": "none",
              "C10": 6, "C11": -3, "C12": True, "C13": False, "C14": False, "C15": "A97", "C16": 1,
              "C17": "ok", "C18": 46353, "C19": 0.75, "C20": 6, "C21": 6, "C22": 12, "C23": "site",
              "C24": "ab"}  # fmt: skip
    for name, want in expect.items():
        assert val(sheet, name) == want, name
    assert val(sheet, "C6") is REF
    # volatile: INDIRECT follows the text in B1
    make({"B1": "A3"}, wb)
    assert val(sheet, "C2") == 9


def test_3d_reference_when_sheets_are_deleted():
    from exqui.core.editing.commands import AddSheet, RemoveSheet, SetCells
    from exqui.core.model.sheet import DEFAULT_STYLE, Sheet

    wb, summary = make({})
    sheets = []
    for i, name in enumerate(("Jan", "Feb", "Mar")):
        sh = Sheet(name)
        wb.execute(AddSheet(sh, i + 1))
        wb.execute(SetCells(sh, {(0, 0): (str(i + 1), DEFAULT_STYLE)}))
        sheets.append(sh)
    jan, feb, mar = sheets
    make({"A1": "=SUM(Jan:Mar!A1)", "A2": "=SUM(Mar:Jan!A1)"}, wb)
    assert val(summary, "A1") == 6
    wb.execute(RemoveSheet(feb))  # middle sheet: span shrinks by itself
    assert raw(summary, "A1") == "=SUM(Jan:Mar!A1)" and val(summary, "A1") == 4
    wb.execute(RemoveSheet(mar))  # end sheet: replaced by its neighbour
    assert raw(summary, "A1") == "=SUM(Jan!A1)" and val(summary, "A1") == 1
    assert raw(summary, "A2") == "=SUM(Jan!A1)"
    wb.execute(RemoveSheet(jan))
    # plain references to deleted sheets keep their text and evaluate to #REF!
    from exqui.core.model.values import REF

    assert raw(summary, "A1") == "=SUM(Jan!A1)" and val(summary, "A1") is REF
    wb.undo()
    wb.undo()
    wb.undo()
    assert raw(summary, "A1") == "=SUM(Jan:Mar!A1)" and raw(summary, "A2") == "=SUM(Mar:Jan!A1)"
    assert val(summary, "A1") == 6


@pytest.mark.parametrize("formula,result", [
    ("=ISNUMBER(1/0)", False), ("=ISTEXT(1/0)", False), ("=ISLOGICAL(1/0)", False),
    ("=ISBLANK(1/0)", False), ("=ISNUMBER(A1)", False), ("=ISTEXT(A1)", False),
    ("=ISNUMBER(A2)", True), ("=ISBLANK(A3)", True), ("=ISTEXT(B1)", True),
])  # fmt: skip
def test_is_functions_swallow_errors(formula, result):
    """Like Excel: ISNUMBER/ISTEXT/ISLOGICAL/ISBLANK of an error give FALSE."""
    _wb, sheet = make({"A1": "=1/0", "A2": "5", "B1": "x", "C1": formula})
    assert val(sheet, "C1") == result


def test_averageif_propagates_errors_like_sumif():
    """Errors in matching cells propagate; non-matching ones are ignored."""
    _wb, sheet = make({
        "A1": "x", "A2": "x", "A3": "y", "B1": "1", "B2": "=1/0", "B3": "=NA()",
        "C1": '=AVERAGEIF(A1:A3,"x",B1:B3)', "C2": '=SUMIF(A1:A3,"x",B1:B3)',
        "C3": '=AVERAGEIF(A1:A3,"y",B1:B3)', "C4": '=AVERAGEIF(A1:A3,"z",B1:B3)',
        "C5": '=AVERAGEIF(A1:A1,"x",B1:B1)',
    })  # fmt: skip
    assert val(sheet, "C1") == DIV0 and val(sheet, "C2") == DIV0
    assert val(sheet, "C3") == NA and val(sheet, "C4") == DIV0 and val(sheet, "C5") == 1


@pytest.mark.parametrize("text", ["inf", "-inf", "nan", "1_0", "infinity"])
def test_python_float_spellings_are_not_numbers(text):
    """Criteria and text-to-number coercion accept decimal numbers only."""
    _wb, sheet = make({
        "A1": text, "A2": "5",
        "B1": f'=COUNTIF(A1:A2,"{text}")', "B2": f'=COUNTIF(A1:A2,"<>{text}")',
        "B3": f'="{text}"+1',
    })  # fmt: skip
    assert val(sheet, "B1") == 1  # matches the text cell only
    assert val(sheet, "B2") == 1
    assert val(sheet, "B3") == VALUE


@pytest.mark.parametrize("text", ["1e3", " 2.5 ", ".5", "-3", "+4."])
def test_decimal_spellings_still_numbers(text):
    _wb, sheet = make({"A1": "1000", "A2": "2.5", "A3": "0.5", "A4": "-3", "A5": "4",
                      "B1": f'=COUNTIF(A1:A5,"={text}")', "B2": f'="{text}"*1'})  # fmt: skip
    assert val(sheet, "B1") == 1
    assert isinstance(val(sheet, "B2"), float)


@pytest.mark.parametrize(
    "formula,result",
    [
        ('=TEXTBEFORE("a-b-c","-",3,0,1)', "a-b-c"),
        ('=TEXTBEFORE("a-b-c","-",2,0,1)', "a-b"),
        ('=TEXTBEFORE("a-b-c","-",4,0,1)', NA),
        ('=TEXTAFTER("a-b-c","-",-3,0,1)', "a-b-c"),
        ('=TEXTAFTER("a-b-c","-",3,0,1)', ""),
        ('=TEXTBEFORE("abc","x",1,0,1)', "abc"),
        ('=TEXTAFTER("abc","x",-1,0,1)', "abc"),
        ('=TEXTAFTER("abc","x",1,0,1)', ""),
        ('=TEXTBEFORE("abc","x",1,0,0)', NA),
    ],
)
def test_textbefore_after_match_end(formula, result):
    """match_end=1: the text end (start when searching backwards) is a delimiter."""
    _wb, sheet = make({"A1": formula})
    assert val(sheet, "A1") == result


def test_settle_recalculates_volatile_cells():
    """Like Workbook.flush."""
    wb, sheet = make({"A1": "=RAND()"})
    seen = {val(sheet, "A1")}
    for _ in range(5):
        wb.settle()
        seen.add(val(sheet, "A1"))
    assert len(seen) > 1


@pytest.mark.parametrize("formula,result", [
    ("=XLOOKUP(2,A1:A6,B1:B6)", "two"), ("=XLOOKUP(2.5,A1:A6,B1:B6)", NA),
    ('=XLOOKUP("2",A1:A6,B1:B6)', NA), ("=XLOOKUP(TRUE,A1:A6,B1:B6)", "yes"),
    ('=XLOOKUP("APPLE",A1:A6,B1:B6)', "apple"), ('=XLOOKUP("ap*",A1:A6,B1:B6)', NA),
    ('=XLOOKUP("ap*",A1:A6,B1:B6,,2)', "apple"), ("=XLOOKUP(2.5,A1:A6,B1:B6,,-1)", "two"),
    ("=XLOOKUP(2.5,A1:A6,B1:B6,,1)", "three"), ("=XLOOKUP(3,A1:A6,B1:B6,,1)", "three"),
    ("=XLOOKUP(9,A1:A6,B1:B6,,1)", NA), ("=XLOOKUP(2,A1:A6,B1:B6,,0,-1)", "two again"),
    ('=MATCH("ap*",A1:A6,0)', 4), ("=MATCH(2,A1:A6,0)", 2), ('=VLOOKUP("APPLE",A1:B6,2,0)', "apple"),
])  # fmt: skip
def test_lookup_exact_semantics(formula, result):
    """XLOOKUP and MATCH/VLOOKUP: same type, case-insensitive text; wildcards
    only for MATCH/VLOOKUP mode 0."""
    _wb, sheet = make({
        "A1": "1", "A2": "2", "A3": "3", "A4": "apple", "A5": "TRUE", "A6": "2",
        "B1": "one", "B2": "two", "B3": "three", "B4": "apple", "B5": "yes", "B6": "two again",
        "C1": formula,
    })  # fmt: skip
    assert val(sheet, "C1") == result


@pytest.mark.parametrize("formula,result", [
    ("=SUMPRODUCT(--ISNUMBER(A1:A4))", 2), ("=SUMPRODUCT(--ISTEXT(A1:A4))", 1),
    ("=SUMPRODUCT(--ISBLANK(A1:A5))", 1), ("=SUMPRODUCT(--ISERROR(A1:A4))", 1),
    ("=SUMPRODUCT(--ISNA(A1:A4))", 0), ("=SUMPRODUCT(--ISLOGICAL(A1:A4))", 0),
    ("=SUMPRODUCT(ISNUMBER(A1:A4)*B1:B4)", 40), ("=SUMPRODUCT(--ISNUMBER({1,\"a\",2}))", 2),
    ("=SUMPRODUCT(--ISERROR(1/A1:A2))", 1), ("=ISNUMBER(A1:A4)", False),  # C1: row 1 -> A1
])  # fmt: skip
def test_is_functions_lift_over_ranges(formula, result):
    """Inside another function IS* test each element; errors are tested, not propagated."""
    _wb, sheet = make({"A1": "=1/0", "A2": "5", "A3": "x", "A4": "7",
                      "B1": "1", "B2": "10", "B3": "100", "B4": "30", "C1": formula})  # fmt: skip
    assert val(sheet, "C1") == result
