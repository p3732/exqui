# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""LAMBDA, calling functions held by names, MAP/REDUCE/SCAN/BYROW/BYCOL/MAKEARRAY."""

from exqui.core.base.address import parse_cell
from exqui.core.base.values import CALC, NAME, VALUE
from exqui.core.editing.commands import SetCells, SetName
from exqui.core.formula import parse_formula, to_formula
from exqui.core.model.names import parse_definition
from exqui.core.model.sheet import DEFAULT_STYLE
from helpers import make, open_xlsx, val


def test_parse_and_print_invocation():
    for text in ("=LAMBDA(x,x+1)(5)", "=LET(f,LAMBDA(x,x*2),f(3))", "=(A1)+(B1)"):
        assert to_formula(parse_formula(text)) == text
    assert to_formula(parse_formula("=sum(1)+myFn(2)")) == "=SUM(1)+myFn(2)"


def test_lambda_and_let():
    _wb, sheet = make(
        {
            "A1": "=LAMBDA(x,x+1)(5)",
            "A2": "=LET(f,LAMBDA(x,y,x*y),f(3,4))",
            "A3": "=LAMBDA(x,x)",  # not called
            "A4": "=LAMBDA(x,x+1)(1,2)",  # wrong number of arguments
            "A5": "=LET(k,10,f,LAMBDA(x,x+k),f(1))",  # sees names around it
            "A6": "=NOSUCH(1)",
            "A7": '=LAMBDA(x,y,IF(ISOMITTED(y),"none",y))(1,)',
        }
    )
    assert val(sheet, "A1") == 6 and val(sheet, "A2") == 12
    assert val(sheet, "A3") == CALC and val(sheet, "A4") == VALUE
    assert val(sheet, "A5") == 11 and val(sheet, "A6") == NAME
    assert val(sheet, "A7") == "none"


def test_named_lambda_recursion_and_updates():
    wb, sheet = make({"A1": "5", "B1": "=FACT2(A1)", "B2": "=Double(4)"})
    fact = parse_definition("=LAMBDA(n,IF(n<=1,1,n*FACT2(n-1)))", "Sheet1")
    wb.execute(SetName("FACT2", fact))
    wb.execute(SetName("Double", parse_definition("=LAMBDA(x,x*2)", "Sheet1")))
    assert val(sheet, "B1") == 120 and val(sheet, "B2") == 8
    wb.execute(SetName("Double", parse_definition("=LAMBDA(x,x*3)", "Sheet1")))
    assert val(sheet, "B2") == 12  # users follow a changed definition
    wb.execute(SetCells(sheet, {parse_cell("A1"): ("4", DEFAULT_STYLE)}))
    assert val(sheet, "B1") == 24


def test_helper_functions():
    _wb, sheet = make({
        "A1": "1", "A2": "2", "A3": "3", "B1": "10", "B2": "20", "B3": "30",
        "D1": "=MAP(A1:A3,LAMBDA(x,x*x))",
        "E1": "=MAP(A1:A3,B1:B3,LAMBDA(a,b,a+b))",
        "F1": "=REDUCE(0,A1:B3,LAMBDA(acc,v,acc+v))",
        "G1": "=SCAN(0,A1:A3,LAMBDA(acc,v,acc+v))",
        "H1": "=BYROW(A1:B3,LAMBDA(r,SUM(r)))",
        "I1": "=BYCOL(A1:B3,LAMBDA(c,MAX(c)))",
        "I3": "=MAKEARRAY(2,3,LAMBDA(r,c,r*10+c))",
        "M1": "=MAP(A1:A2,LAMBDA(x,A1:A2))",  # nested arrays
    })  # fmt: skip
    assert [val(sheet, f"D{i}") for i in (1, 2, 3)] == [1, 4, 9]
    assert [val(sheet, f"E{i}") for i in (1, 2, 3)] == [11, 22, 33]
    assert val(sheet, "F1") == 66
    assert [val(sheet, f"G{i}") for i in (1, 2, 3)] == [1, 3, 6]
    assert [val(sheet, f"H{i}") for i in (1, 2, 3)] == [11, 22, 33]
    assert [val(sheet, c) for c in ("I1", "J1")] == [3, 30]
    assert [val(sheet, c) for c in ("I3", "K3", "I4", "K4")] == [11, 13, 21, 23]
    assert val(sheet, "M1") == CALC


def test_optional_parameters():
    _wb, sheet = make(
        {
            "A1": "=LAMBDA(x,[y],IF(ISOMITTED(y),x,x+y))(1)",
            "A2": "=LAMBDA(x,[y],IF(ISOMITTED(y),x,x+y))(1,2)",
            "A3": "=LAMBDA(x,[y],x)()",  # x is required
            "A4": "=LAMBDA([y],x,x)(1)",  # optional parameters come last
            "A5": "=LAMBDA(x,[y],x)(1,2,3)",
        }
    )
    assert val(sheet, "A1") == 1 and val(sheet, "A2") == 3
    assert val(sheet, "A3") == VALUE and val(sheet, "A4") == VALUE and val(sheet, "A5") == VALUE
    assert to_formula(parse_formula("=LAMBDA(x,[y],x)")) == "=LAMBDA(x,[y],x)"


def test_deep_recursion():
    wb, sheet = make({"A1": "=Steps(5000)"})
    wb.execute(SetName("Steps", parse_definition("=LAMBDA(n,IF(n<=0,0,1+Steps(n-1)))", "Sheet1")))
    assert val(sheet, "A1") == 5000


def test_optional_parameters_in_xlsx(tmp_path):
    from exqui.core.fileio import xlsx_io

    wb, _sheet = make({"A1": "=AddOpt(1)", "A2": "=AddOpt(1,2)"})
    wb.execute(
        SetName("AddOpt", parse_definition("=LAMBDA(x,[y],IF(ISOMITTED(y),x,x+y))", "Sheet1"))
    )
    path = tmp_path / "opt.xlsx"
    xlsx_io.save(wb.workbook, str(path))
    import zipfile

    assert b"[_xlpm.y]" in zipfile.ZipFile(path).read("xl/workbook.xml")
    back = open_xlsx(str(path))[0].workbook
    assert back.names["addopt"].ref_text() == "LAMBDA(x,[y],IF(ISOMITTED(y),x,x+y))"
    assert back.sheets[0].value(0, 0) == 1 and back.sheets[0].value(1, 0) == 3
