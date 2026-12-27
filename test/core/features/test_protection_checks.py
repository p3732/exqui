# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

import base64
import itertools
import zipfile

import pytest
from exqui.core.base.address import MAX_COLS, MAX_ROWS, Range
from exqui.core.editing import sheet_ops
from exqui.core.editing.commands import (
    SetCells,
    SetSheetProtection,
    SetWorkbookProtection,
)
from exqui.core.features import protection_checks
from exqui.core.model.operations import Operation, SheetOperation
from exqui.core.model.protection import (
    DEFAULT_ALLOWED,
    LOCK_CELLS,
    ActionProtection,
    EditRange,
    Password,
    SheetProtection,
    WorkbookProtection,
    cell_locked,
)
from exqui.core.model.sheet import DEFAULT_STYLE
from exqui.core.util import password_hash
from helpers import make, open_xlsx, reload_native, reload_xlsx

R = Range.parse
UNLOCKED = DEFAULT_STYLE.with_(locked=False)


@pytest.mark.parametrize("password", ["", "test", "Geheim123", "a" * 15, "pässwört"])
def test_legacy_hash_matches_libraries(password):
    from openpyxl.utils.protection import hash_password
    from xlsxwriter.worksheet import Worksheet

    ours = password_hash.legacy_hash(password)
    assert ours == Worksheet()._encode_password(password)
    if password.isascii():  # openpyxl hashes the same way for ASCII text
        assert ours == hash_password(password)


def test_password_matching():
    pw = Password.make("secret")
    assert pw.matches("secret") and not pw.matches("Secret")
    assert Password.make("") is None
    assert Password(pw.hash.lower()).matches("secret")  # hex case does not matter
    salt = base64.b64encode(b"0123456789abcdef").decode()
    value = password_hash.iterated_hash("secret", "SHA-512", salt, 1000)
    sha = Password(value, "SHA-512", salt, 1000)
    assert sha.matches("secret") and not sha.matches("secret ")
    assert not Password("x", "WHIRLPOOL", salt, 1).matches("secret")
    assert Password.from_dict(sha.to_dict()) == sha


def test_blocked_operations():
    wb, sheet = make({"A1": "1", "B1": "2"})
    wb.execute(SetCells(sheet, {(0, 1): ("2", UNLOCKED)}))
    assert protection_checks.blocked(sheet, Operation.EDIT, R("A1")) is None  # not protected
    wb.execute(SetSheetProtection(sheet, SheetProtection()))
    assert (
        protection_checks.blocked(sheet, Operation.EDIT, R("A1"))
        == protection_checks.LOCKED_MESSAGE
    )
    assert protection_checks.blocked(sheet, Operation.EDIT, R("B1")) is None
    assert (
        protection_checks.blocked(sheet, Operation.EDIT, R("B1:B2")) is not None
    )  # B2 is locked (default)
    assert (
        protection_checks.blocked(sheet, Operation.FORMAT, R("B1"))
        == protection_checks.SHEET_MESSAGE
    )
    assert protection_checks.blocked(sheet, Operation.MERGE, R("B1")) is not None
    assert protection_checks.selectable(sheet, 0, 0) and protection_checks.selectable(sheet, 0, 1)
    allowed = DEFAULT_ALLOWED - {ActionProtection.SELECT_LOCKED_CELLS} | {
        ActionProtection.FORMAT_CELLS,
        ActionProtection.DELETE_ROWS,
    }
    wb.execute(SetSheetProtection(sheet, SheetProtection(allowed)))
    assert not protection_checks.selectable(sheet, 0, 0) and protection_checks.selectable(
        sheet, 0, 1
    )
    assert (
        protection_checks.blocked(sheet, Operation.FORMAT, R("A1"))
        == protection_checks.LOCKED_MESSAGE
    )  # unlike Excel
    assert protection_checks.blocked(sheet, Operation.FORMAT, R("B1")) is None
    assert (
        protection_checks.blocked(sheet, Operation.DELETE_ROWS, Range(0, 0, 0, MAX_COLS - 1))
        is not None
    )  # A1 locked
    assert (
        protection_checks.blocked(sheet, Operation.INSERT_ROWS, Range(0, 0, 0, MAX_COLS - 1))
        is not None
    )
    wb.undo()
    wb.undo()
    assert sheet.protection is None
    # workbook structure
    assert protection_checks.structure_blocked(wb.workbook, SheetOperation.ADD) is None
    wb.execute(SetWorkbookProtection(WorkbookProtection()))
    assert (
        protection_checks.structure_blocked(wb.workbook, SheetOperation.RENAME)
        == protection_checks.STRUCTURE_MESSAGE
    )


def test_clear_style_keeps_lock_flag():
    style = DEFAULT_STYLE.with_(locked=False, bold=True)
    assert style.cleared() == DEFAULT_STYLE.with_(locked=False)


def _protected_book():
    wb, sheet = make({"A1": "=1+1", "B1": "x"})
    wb.execute(
        SetCells(
            sheet,
            {
                (0, 0): ("=1+1", DEFAULT_STYLE.with_(locked=True)),
                (0, 1): ("x", UNLOCKED),
            },
        )
    )
    allowed = frozenset({"select_unlocked_cells", "format_columns", "sort", "objects"})
    sheet.protection = SheetProtection(allowed, Password.make("pw"))
    wb.workbook.protection = WorkbookProtection(password=Password.make("book"))
    return wb, sheet


def test_native_round_trip(tmp_path):

    wb, sheet = _protected_book()
    back = reload_native(wb.workbook, tmp_path)
    s = back.workbook.sheets[0]
    assert s.protection == sheet.protection and back.workbook.protection == wb.workbook.protection
    assert s.style(0, 0).locked and s.style(0, 1).locked is False
    assert cell_locked(s, 1, 1)  # unset: Excel's default (locked)


def test_xlsx_round_trip(tmp_path):

    wb, sheet = _protected_book()
    back, report = reload_xlsx(wb.workbook, tmp_path)
    s = back.workbook.sheets[0]
    assert s.protection.allowed == sheet.protection.allowed
    assert s.protection.password.matches("pw")
    assert back.workbook.protection.structure and back.workbook.protection.password.matches("book")
    assert cell_locked(s, 0, 0) and not s.style(0, 1).locked
    assert not report.summary()


def test_xlsx_iterated_hashes_survive_export(tmp_path):
    from exqui.core.fileio import xlsx_io

    wb, sheet = make({"A1": "1"})
    salt = base64.b64encode(b"saltsaltsaltsalt").decode()
    sha = Password(password_hash.iterated_hash("pw", "SHA-512", salt, 100), "SHA-512", salt, 100)
    sheet.protection = SheetProtection(password=sha)
    wb.workbook.protection = WorkbookProtection(password=sha)
    path = tmp_path / "s.xlsx"
    xlsx_io.save(wb.workbook, str(path))
    with zipfile.ZipFile(path) as z:
        sheet_xml = z.read("xl/worksheets/sheet1.xml").decode()
        book_xml = z.read("xl/workbook.xml").decode()
    assert 'algorithmName="SHA-512"' in sheet_xml and "workbookHashValue" in book_xml
    back, _ = open_xlsx(str(path))
    assert back.workbook.sheets[0].protection.password == sha
    assert back.workbook.protection.password == sha and back.workbook.protection.password.matches(
        "pw"
    )


def test_xlsx_import_from_openpyxl(tmp_path):
    import openpyxl
    from openpyxl.styles import Protection
    from openpyxl.workbook.protection import WorkbookProtection as OxlWorkbookProtection

    book = openpyxl.Workbook()
    ws = book.active
    ws["A1"] = 1
    ws["A2"] = 2
    ws["A2"].protection = Protection(locked=False)
    ws.protection.sheet = True
    ws.protection.password = "abc"
    ws.protection.formatCells = False  # allowed
    book.security = OxlWorkbookProtection(lockStructure=True)
    path = tmp_path / "o.xlsx"
    book.save(path)
    back, _ = open_xlsx(str(path))
    s = back.workbook.sheets[0]
    assert s.protection.allows(ActionProtection.FORMAT_CELLS) and not s.protection.allows(
        ActionProtection.INSERT_ROWS
    )
    assert s.protection.allows(ActionProtection.SELECT_LOCKED_CELLS)
    assert s.protection.password.matches("abc")
    assert s.style(1, 0).locked is False and cell_locked(s, 0, 0)
    assert s.cols.lock is None and not protection_checks.cells_only(s)
    assert back.workbook.protection.structure and back.workbook.protection.password is None


def test_lock_cells_of_several_ranges():
    from exqui.core.editing import sheet_ops

    wb, sheet = make({"A1": "1"})
    columns = Range(0, 2, MAX_ROWS - 1, 2)
    wb.execute(sheet_ops.set_cell_protection(sheet, [R("A1"), columns, R("E5")], locked=True))
    assert sheet.protection == LOCK_CELLS
    locked = [protection_checks.is_locked(sheet, r, c) for r, c in ((0, 0), (9, 2), (4, 4))]
    assert locked == [True, True, True]
    assert not protection_checks.is_locked(sheet, 0, 1)
    wb.undo()  # one step, protection included
    assert sheet.protection is None and sheet.style(0, 0).locked is None


def test_lock_cells_protects_only_them():
    from exqui.core.editing import sheet_ops

    wb, sheet = make({"A1": "1", "B1": "2"})
    assert not protection_checks.is_locked(sheet, 0, 0)  # unprotected: nothing locked
    wb.execute(sheet_ops.set_cell_protection(sheet, R("A1"), locked=True))
    assert sheet.protection == LOCK_CELLS
    assert (
        protection_checks.blocked(sheet, Operation.EDIT, R("A1"))
        == protection_checks.LOCKED_MESSAGE
    )
    assert (
        protection_checks.blocked(sheet, Operation.EDIT, R("B1:C9")) is None
    )  # others stay editable
    assert (
        protection_checks.blocked(sheet, Operation.FORMAT, R("A1"))
        == protection_checks.LOCKED_MESSAGE
    )
    assert protection_checks.blocked(sheet, Operation.FORMAT, R("B1:C9")) is None
    assert protection_checks.blocked(sheet, Operation.MERGE, R("B1:C1")) is None
    assert protection_checks.blocked(sheet, Operation.MERGE, R("A1:B1")) is not None
    assert protection_checks.blocked(sheet, Operation.CELL_PROTECTION) is None
    wb.execute(sheet_ops.set_cell_protection(sheet, R("B1"), locked=True))
    wb.execute(sheet_ops.set_cell_protection(sheet, R("A1"), locked=False))
    assert sheet.protection is not None  # B1 is still locked
    wb.execute(sheet_ops.set_cell_protection(sheet, R("B1"), locked=False))
    assert sheet.protection is None  # nothing left to protect
    wb.undo()
    wb.undo()
    assert sheet.protection == LOCK_CELLS and sheet.style(0, 0).locked is True
    # protections with their own settings stay when the last cell is unlocked
    sheet.protection = SheetProtection()
    wb.execute(sheet_ops.set_cell_protection(sheet, R("A1:B1"), locked=False))
    assert sheet.protection is not None


def test_xlsx_lock_cells_round_trip(tmp_path):
    from exqui.core.editing import sheet_ops
    from exqui.core.fileio import xlsx_io

    wb, sheet = make({"A1": "1", "B1": "2"})
    wb.execute(sheet_ops.set_cell_protection(sheet, R("A1"), locked=True))
    sheet.cols.set_size(3, 150)
    path = tmp_path / "l.xlsx"
    xlsx_io.save(wb.workbook, str(path))
    import openpyxl

    ws = openpyxl.load_workbook(path).active
    assert ws["A1"].protection.locked and not ws["B1"].protection.locked
    back, _ = open_xlsx(str(path))
    s = back.workbook.sheets[0]
    assert protection_checks.cells_only(s) and s.protection.allowed == frozenset(ActionProtection)
    assert protection_checks.is_locked(s, 0, 0) and not protection_checks.is_locked(s, 0, 1)
    assert not protection_checks.is_locked(s, 50, 3) and s.cols.size(3) == 150


def test_xlsx_export_leaves_nothing_when_protection_patch_fails(tmp_path, monkeypatch):
    """Neither an unprotected file nor a temporary file is left behind."""
    from exqui.core.fileio import xlsx_io

    wb, sheet = make({"A1": "1"})
    # an iterated hash (as from an Excel file) is patched into the zip
    salt = "c2FsdA=="
    hashed = password_hash.iterated_hash("pw", "SHA-512", salt, 1000)
    sheet.protection = SheetProtection(password=Password(hashed, "SHA-512", salt, 1000))

    def broken(path, patches):
        raise OSError("disk full")

    monkeypatch.setattr(xlsx_io, "_patch_zip", broken)
    target = tmp_path / "out.xlsx"
    with pytest.raises(OSError):
        xlsx_io.save(wb.workbook, str(target))
    assert list(tmp_path.iterdir()) == []


def test_locked_ranges_as_rectangles():
    from exqui.core.editing import sheet_ops

    wb, sheet = make({})
    for rng in ("B2:C4", "E1", "A6:D6", "A7:B7"):
        wb.execute(sheet_ops.set_cell_protection(sheet, Range.parse(rng), locked=True))
    assert [r.to_a1() for r in protection_checks.locked_ranges(sheet)] == [
        "E1",
        "B2:C4",
        "A6:D6",
        "A7:B7",
    ]
    wb.execute(sheet_ops.set_cell_protection(sheet, Range.parse("A1:E9"), locked=False))
    assert protection_checks.locked_ranges(sheet) == []


def test_xlsx_hidden_formulas_reported(tmp_path):
    import openpyxl
    from openpyxl.styles import Protection

    book = openpyxl.Workbook()
    book.active["A1"] = "=1+1"
    book.active["A1"].protection = Protection(hidden=True)
    path = tmp_path / "hidden.xlsx"
    book.save(path)
    back, report = open_xlsx(str(path))
    assert "hidden formulas" in report.summary()
    assert back.workbook.sheets[0].raw(0, 0) == "=1+1"


def test_line_locks_precede_like_xlsx():
    wb, sheet = make({"A1": "1"})
    sheet.protection = SheetProtection()
    assert protection_checks.is_locked(sheet, 5, 5)  # nothing set: locked
    sheet.cols.set_locks(None, {1: False})  # column B unlocked
    sheet.rows.set_locks(None, {2: True})  # row 3 locked
    assert not protection_checks.is_locked(sheet, 0, 1) and protection_checks.is_locked(sheet, 2, 1)
    assert protection_checks.is_locked(sheet, 0, 0)
    assert not protection_checks.locked_cells_in(sheet, R("B1:B2"))
    assert protection_checks.locked_cells_in(sheet, R("B1:B3"))
    assert not protection_checks.any_locked(sheet, R("B1:B2"))
    assert protection_checks.any_locked(sheet, R("B1:B3"))
    assert protection_checks.any_unlocked(sheet, R("A1:B1"))
    assert not protection_checks.any_unlocked(sheet, R("A3:C3"))
    assert protection_checks.locked_cells_in(sheet, Range.of(0, 1, MAX_ROWS - 1, 2))  # B:C
    wb.execute(SetCells(sheet, {(2, 1): ("", UNLOCKED)}))  # its own flag wins
    assert not protection_checks.locked_cells_in(sheet, R("B1:B9"))
    assert not protection_checks.cells_only(sheet)
    sheet.cols.set_locks(False, {3: True})
    assert protection_checks.cells_only(sheet) and protection_checks.locked_cells_in(sheet, R("D9"))
    assert not protection_checks.locked_cells_in(sheet, R("E4:Z99"))  # below locked row 3
    assert Range.of(0, 3, MAX_ROWS - 1, 3) in protection_checks.locked_ranges(sheet)


def test_any_locked_and_unlocked_match_each_cell():
    wb, sheet = make({"A1": "1"})
    assert protection_checks.any_unlocked(sheet, R("A1")) and not protection_checks.any_locked(
        sheet, R("A1")
    )
    wb.execute(sheet_ops.set_cell_protection(sheet, R("B2:C3"), locked=True))
    row = Range(4, 0, 4, MAX_COLS - 1)
    wb.execute(sheet_ops.set_cell_protection(sheet, row, locked=True))
    wb.execute(sheet_ops.set_cell_protection(sheet, R("C5"), locked=False))
    for top, left, rows, cols in itertools.product(range(6), range(5), (1, 2, 3), (1, 2, 3)):
        rng = Range(top, left, top + rows - 1, left + cols - 1)
        cells = {protection_checks.is_locked(sheet, *rc) for rc in rng.cells()}
        found = protection_checks.any_locked(sheet, rng), protection_checks.any_unlocked(sheet, rng)
        assert found == (True in cells, False in cells), rng


def test_protecting_unlocks_columns_undoably():
    from exqui.core.editing import sheet_ops

    wb, sheet = make({"A1": "1"})
    wb.execute(sheet_ops.set_cell_protection(sheet, R("A1"), locked=True))
    assert protection_checks.cells_only(sheet) and not protection_checks.is_locked(sheet, 0, 1)
    wb.undo()
    assert sheet.protection is None and sheet.cols.lock is None


def test_line_locks_follow_inserts_and_undo():
    from exqui.core.base.address import Axis
    from exqui.core.editing.commands import DeleteLines, InsertLines

    wb, sheet = make({"A1": "1"})
    sheet.cols.set_locks(False, {2: True})
    wb.execute(InsertLines(sheet, Axis.COL, 0, 2))
    assert sheet.cols.locks == {4: True}
    wb.execute(DeleteLines(sheet, Axis.COL, 4, 1))
    assert sheet.cols.locks == {} and sheet.cols.lock is False
    wb.undo()
    assert sheet.cols.locks == {4: True}


def test_native_line_locks(tmp_path):

    wb, sheet = make({"A1": "1"})
    sheet.protection = SheetProtection()
    sheet.cols.set_locks(False, {3: True})
    sheet.rows.set_locks(None, {5: True})
    s = reload_native(wb.workbook, tmp_path).workbook.sheets[0]
    assert (s.cols.lock, s.cols.locks, s.rows.lock, s.rows.locks) == (
        False,
        {3: True},
        None,
        {5: True},
    )
    assert protection_checks.cells_only(s) and protection_checks.is_locked(s, 0, 3)


def test_xlsx_partly_unlocked_columns(tmp_path):
    """Excel template: input columns B:D unlocked, also their empty cells."""
    import openpyxl
    from openpyxl.styles import Protection

    book = openpyxl.Workbook()
    ws = book.active
    ws["A1"] = "label"
    ws.column_dimensions.group("B", "D")
    ws.column_dimensions["B"].protection = Protection(locked=False)
    ws.protection.sheet = True
    path = tmp_path / "t.xlsx"
    book.save(path)
    back, _ = open_xlsx(str(path))
    s = back.workbook.sheets[0]
    assert not protection_checks.is_locked(s, 9, 1) and not protection_checks.is_locked(s, 9, 3)
    assert protection_checks.is_locked(s, 0, 0) and protection_checks.is_locked(s, 9, 4)
    s = reload_xlsx(back.workbook, tmp_path)[0].workbook.sheets[0]
    assert not protection_checks.is_locked(s, 9, 2) and protection_checks.is_locked(s, 9, 4)


def test_xlsx_locked_line_in_own_protection(tmp_path):
    """A column or row locked in Excel locks only itself."""
    import xlsxwriter

    path = tmp_path / "x.xlsx"
    book = xlsxwriter.Workbook(str(path))
    ws = book.add_worksheet()
    unlocked = book.add_format({"locked": False})
    ws.set_column(0, MAX_COLS - 1, None, unlocked)
    ws.set_column(2, 2, None, None)  # C locked
    ws.set_row(4, None, book.add_format({"locked": True}))  # row 5 locked
    ws.write(0, 0, 1, unlocked)
    ws.protect()
    book.close()
    back, _ = open_xlsx(str(path))
    s = back.workbook.sheets[0]
    assert protection_checks.cells_only(s)
    assert protection_checks.is_locked(s, 9, 2) and protection_checks.is_locked(s, 4, 7)
    assert not protection_checks.is_locked(s, 9, 1) and not protection_checks.is_locked(s, 0, 0)
    s = reload_xlsx(back.workbook, tmp_path)[0].workbook.sheets[0]
    assert protection_checks.is_locked(s, 9, 2) and protection_checks.is_locked(s, 4, 7)
    assert not protection_checks.is_locked(s, 9, 1)


def test_locking_whole_lines_beyond_the_used_area():
    from exqui.core.editing import sheet_ops

    wb, sheet = make({"A1": "1", "C2": "x"})
    columns = Range.of(0, 2, MAX_ROWS - 1, 3)  # C:D
    wb.execute(sheet_ops.set_cell_protection(sheet, columns, locked=True))
    assert protection_checks.cells_only(sheet)
    assert protection_checks.is_locked(sheet, 5000, 3) and not protection_checks.is_locked(
        sheet, 5000, 4
    )
    assert sheet.style(1, 2).locked is None  # C2 follows its column
    rows = Range.of(9, 0, 10, MAX_COLS - 1)  # rows 10:11
    wb.execute(sheet_ops.set_cell_protection(sheet, rows, locked=True))
    assert protection_checks.is_locked(sheet, 10, 9000) and not protection_checks.is_locked(
        sheet, 11, 0
    )
    # unlocking C:D again: row 10's flag would win, so its crossings get their own
    wb.execute(sheet_ops.set_cell_protection(sheet, columns, locked=False))
    assert not protection_checks.is_locked(sheet, 9, 2) and protection_checks.is_locked(sheet, 9, 1)
    assert not protection_checks.is_locked(sheet, 5000, 3)
    wb.execute(sheet_ops.set_cell_protection(sheet, rows, locked=False))
    assert sheet.protection is None  # nothing locked any more
    wb.undo()
    assert protection_checks.is_locked(sheet, 10, 9000)


def test_locking_the_whole_sheet_keeps_exqui_protection():
    from exqui.core.editing import sheet_ops

    wb, sheet = make({"A1": "1"})
    wb.execute(sheet_ops.set_cell_protection(sheet, R("A1"), locked=True))
    everything = Range.of(0, 0, MAX_ROWS - 1, MAX_COLS - 1)
    wb.execute(sheet_ops.set_cell_protection(sheet, everything, locked=True))
    assert protection_checks.is_locked(sheet, 99, 99) and sheet.style(0, 0).locked is None
    assert protection_checks.cells_only(sheet)  # still Exqui's: cells can be unlocked again
    assert protection_checks.blocked(sheet, Operation.CELL_PROTECTION) is None
    assert protection_checks.locked_ranges(sheet) == [everything]
    wb.execute(sheet_ops.set_cell_protection(sheet, R("B2"), locked=False))
    assert not protection_checks.is_locked(sheet, 1, 1) and protection_checks.is_locked(sheet, 1, 2)
    wb.execute(sheet_ops.set_cell_protection(sheet, everything, locked=False))
    assert sheet.protection is None


def test_xlsx_locked_columns_beyond_the_used_area(tmp_path):
    from exqui.core.editing import sheet_ops

    wb, sheet = make({"A1": "1"})
    wb.execute(sheet_ops.set_cell_protection(sheet, Range.of(0, 2, MAX_ROWS - 1, 2), locked=True))
    s = reload_xlsx(wb.workbook, tmp_path)[0].workbook.sheets[0]
    assert protection_checks.is_locked(s, 7000, 2) and not protection_checks.is_locked(s, 7000, 1)
    assert protection_checks.cells_only(s)


def test_edit_ranges_unlock_their_cells():
    _wb, sheet = make({"A1": "1", "B2": "2", "D4": "4"})
    sheet.protection = SheetProtection()  # Excel's: everything locked
    sheet.edit_ranges = [EditRange("Inputs", (R("B2:C3"),))]
    assert protection_checks.blocked(sheet, Operation.EDIT, R("B2:C3")) is None
    assert (
        protection_checks.blocked(sheet, Operation.EDIT, R("B2:D4"))
        == protection_checks.LOCKED_MESSAGE
    )
    assert not protection_checks.blocks_editing(sheet, 1, 1) and protection_checks.blocks_editing(
        sheet, 3, 3
    )
    assert protection_checks.is_locked(sheet, 1, 1)  # the flag itself stays
    assert protection_checks.needs_confirmation(sheet, R("B2")) is None


def test_password_edit_ranges_need_a_confirmation():
    _wb, sheet = make({"A1": "1"})
    sheet.protection = SheetProtection()
    secret = EditRange("Secret", (R("B2:C3"),), Password.make("pw"))
    sheet.edit_ranges = [secret]
    assert (
        protection_checks.blocked(sheet, Operation.EDIT, R("B2"))
        == protection_checks.LOCKED_MESSAGE
    )
    assert protection_checks.needs_confirmation(sheet, R("B2")) == secret
    assert protection_checks.needs_confirmation(sheet, R("B2:D4")) is None  # D4 stays locked anyway
    protection_checks.open_edit_range(sheet, secret)
    assert protection_checks.blocked(sheet, Operation.EDIT, R("B2")) is None


def test_edit_ranges_follow_lines_and_files(tmp_path):
    from exqui.core.base.address import Axis
    from exqui.core.editing.commands import InsertLines, SetEditRanges

    wb, sheet = make({"A1": "1"})
    sheet.protection = SheetProtection()
    wb.execute(SetEditRanges(sheet, [EditRange("Range1", (R("B2:C3"), R("E5")))]))
    assert protection_checks.next_edit_range_name(sheet) == "Range2"
    wb.execute(InsertLines(sheet, Axis.ROW, 0, 2))
    assert sheet.edit_ranges[0].ranges == (R("B4:C5"), R("E7"))
    wb.undo()
    assert sheet.edit_ranges[0].ranges == (R("B2:C3"), R("E5"))
    sheet.edit_ranges = [EditRange("Range1", (R("B2:C3"),), Password("CBEB"))]
    assert reload_native(wb.workbook, tmp_path).workbook.sheets[0].edit_ranges == sheet.edit_ranges


def test_xlsx_edit_ranges(tmp_path):
    import xlsxwriter
    from exqui.core.fileio import xlsx_io

    path = tmp_path / "in.xlsx"
    book = xlsxwriter.Workbook(str(path))
    ws = book.add_worksheet()
    ws.write(0, 0, 1)
    ws.unprotect_range("B2:C3", "Inputs")
    ws.unprotect_range("E5", "Secret & more", "pw")
    ws.protect()
    book.close()
    back, report = open_xlsx(str(path))
    s = back.workbook.sheets[0]
    assert [(e.name, e.ranges) for e in s.edit_ranges] == [
        ("Inputs", (R("B2:C3"),)),
        ("Secret & more", (R("E5"),)),
    ]
    assert s.edit_ranges[0].password is None and s.edit_ranges[1].password.matches("pw")
    assert not report.summary()
    assert not protection_checks.blocks_editing(s, 1, 1) and protection_checks.blocks_editing(
        s, 4, 4
    )
    # iterated hashes (newer Excel) are written back as they were
    salt = base64.b64encode(b"0123456789abcdef").decode()
    sha = Password(password_hash.iterated_hash("pw", "SHA-512", salt, 100), "SHA-512", salt, 100)
    s.edit_ranges = [s.edit_ranges[0], EditRange("Sha", (R("G7:G9"),), sha)]
    out = tmp_path / "out.xlsx"
    xlsx_io.save(back.workbook, str(out))
    xml = zipfile.ZipFile(out).read("xl/worksheets/sheet1.xml").decode()
    assert 'name="Sha" algorithmName="SHA-512"' in xml
    again = open_xlsx(str(out))[0].workbook.sheets[0].edit_ranges
    assert again == s.edit_ranges


def test_edit_range_name():
    from exqui.core.editing.commands import SetName
    from exqui.core.model.names import target_for_range

    doc, sheet = make({"A1": "1"})
    doc.execute(SetName("Prices", target_for_range(sheet.name, R("B2:C3"))))
    doc.execute(SetName("Total", target_for_range(sheet.name, R("E5"))))

    def shown(title, *ranges):
        edit = EditRange(title, tuple(R(r) for r in ranges))
        return protection_checks.edit_range_name(doc.workbook, sheet, edit)

    assert shown("Range1", "B2:C3") == "Prices"
    assert shown("Range1", "B2:C3", "E5") == "Prices, Total"
    assert shown("Range1", "B2:C3", "E6") is None
    assert shown("Input", "B2:C4") == "Input"  # Excel's title
