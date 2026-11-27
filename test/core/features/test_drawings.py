"""Drawings: anchors, row/column changes, cut + paste, undo, native format with images."""

import json
import zipfile

import pytest
from exqui.core.editing.commands import DeleteLines, InsertLines, MoveCells, SetDrawings, SetSizes
from exqui.core.features import drawings
from exqui.core.features.drawings import Anchor, Drawing, Image, Marker
from exqui.core.fileio import native
from exqui.core.model.address import Axis, Range
from exqui.core.model.sheet import DEFAULT_COL_WIDTH, DEFAULT_ROW_HEIGHT
from exqui.core.model.workbook import Workbook

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
R = Range.parse


def picture(start=(1, 1), end=(4, 3), behaviour="move_and_size", data=PNG, **kw):
    anchor = Anchor(Marker(*start, 5.0, 2.0), Marker(*end), None, behaviour)
    return Drawing(anchor, Image(data, "png"), **kw)


def setup(*items):
    wb = Workbook.new()
    sheet = wb.sheets[0]
    wb.execute(SetDrawings(sheet, list(items)))
    return wb, sheet


def corners(d):
    a = d.anchor
    return (a.start.row, a.start.col), (a.end.row, a.end.col) if a.end else None


def test_image_type():
    assert drawings.image_type(PNG) == "png"
    assert drawings.image_type(b"\xff\xd8\xff\xe0abc") == "jpeg"
    assert drawings.image_type(b"GIF89a...") == "gif"
    assert drawings.image_type(b"<?xml version='1.0'?><svg xmlns='x'/>") == "svg"
    assert drawings.image_type(b"RIFF\x00\x00\x00\x00WAVE") is None
    assert drawings.image_type(b"hello") is None


def test_geometry_follows_sizes():
    wb, sheet = setup(picture())
    x, y, w, h = drawings.rect(sheet, sheet.drawings[0].anchor)
    assert (x, y) == (DEFAULT_COL_WIDTH + 5, DEFAULT_ROW_HEIGHT + 2)
    assert (w, h) == (2 * DEFAULT_COL_WIDTH - 5, 3 * DEFAULT_ROW_HEIGHT - 2)
    wb.execute(SetSizes(sheet, Axis.ROW, {2: 100}))  # a row inside grows the picture
    assert drawings.rect(sheet, sheet.drawings[0].anchor)[3] == h + 100 - DEFAULT_ROW_HEIGHT
    one_cell = Anchor(Marker(0, 0), None, (40.0, 30.0))
    assert drawings.rect(sheet, one_cell) == (0, 0, 40.0, 30.0)
    back = drawings.anchored(sheet, x, y, w, 50.0)
    assert back.start == Marker(1, 1, 5.0, 2.0) and drawings.rect(sheet, back)[2:] == (w, 50.0)


@pytest.mark.parametrize(
    "behaviour, start, end",
    [
        ("move_and_size", (2, 1), (5, 3)),  # row 1 inserted above: both corners move
        ("move", (2, 1), (5, 3)),
        ("fixed", (1, 1), (4, 3)),
    ],
)
def test_insert_above(behaviour, start, end):
    wb, sheet = setup(picture(behaviour=behaviour))
    wb.execute(InsertLines(sheet, Axis.ROW, 0, 1))
    assert corners(sheet.drawings[0]) == (start, end)


def test_insert_inside_and_delete():
    wb, sheet = setup(picture(), picture(behaviour="move"))
    wb.execute(
        InsertLines(sheet, Axis.ROW, 2, 2)
    )  # inside: the first grows, the second keeps its size
    assert corners(sheet.drawings[0]) == ((1, 1), (6, 3))
    assert corners(sheet.drawings[1]) == ((1, 1), (4, 3))
    wb.undo()
    wb.execute(DeleteLines(sheet, Axis.COL, 0, 2))  # deletes the start column of both
    first = sheet.drawings[0].anchor
    assert (first.start.col, first.start.dx, first.end.col) == (0, 0.0, 1)
    wb.execute(DeleteLines(sheet, Axis.ROW, 0, 10))  # all rows of it: kept without height
    a = sheet.drawings[0].anchor
    assert (a.start.row, a.end.row) == (0, 0) and drawings.rect(sheet, a)[3] == 0
    wb.undo()
    wb.undo()
    assert corners(sheet.drawings[0]) == ((1, 1), (4, 3))


def test_cut_and_paste_moves_pictures_starting_in_the_block():
    wb, sheet = setup(picture(name="in"), picture(start=(9, 9), end=(10, 10), name="out"))
    other = Workbook.new().sheets[0]
    wb.insert_sheet(other, 1)
    wb.flush()
    wb.execute(MoveCells(sheet, R("A1:C3"), sheet, 10, 0))
    moved = {d.name: corners(d) for d in sheet.drawings}
    assert moved == {"in": ((11, 1), (14, 3)), "out": ((9, 9), (10, 10))}
    wb.undo()
    wb.execute(MoveCells(sheet, R("A1:C3"), other, 0, 0))  # to another sheet
    assert [d.name for d in sheet.drawings] == ["out"] and [d.name for d in other.drawings] == [
        "in"
    ]
    wb.undo()
    assert [d.name for d in sheet.drawings] == ["in", "out"] and other.drawings == []


def test_native_container(tmp_path):
    wb, sheet = setup(
        picture(name="Logo", alt_text="Company logo"),
        picture(start=(0, 5), end=(2, 7), behaviour="move"),  # the same image again
        Drawing(Anchor(Marker(3, 3), None, (64.0, 32.0), "fixed"), Image(b"GIF89a-x", "gif")),
    )
    path = tmp_path / "pictures.exqui"
    native.save(wb, str(path))
    with zipfile.ZipFile(path) as z:
        assert sorted(z.namelist()) == ["media/image1.png", "media/image2.gif", "workbook.json"]
        data = json.loads(z.read("workbook.json"))
    assert data["version"] == 2
    entries = data["sheets"][0]["drawings"]
    assert entries[0] == {
        "anchor": {"from": "B2", "from_offset": [5.0, 2.0], "to": "D5"},
        "image": "media/image1.png", "name": "Logo", "alt": "Company logo",
    }  # fmt: skip
    assert entries[1]["image"] == "media/image1.png" and entries[1]["anchor"]["behaviour"] == "move"
    back = native.load(str(path)).sheets[0].drawings
    assert back == sheet.drawings


def test_without_pictures_plain_json_stays(tmp_path):
    wb = Workbook.new()
    path = tmp_path / "plain.exqui"
    native.save(wb, str(path))
    assert not zipfile.is_zipfile(path) and json.loads(path.read_text())["version"] == 1


def test_damaged_container(tmp_path):
    path = tmp_path / "broken.exqui"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("workbook.json", json.dumps({
            "format": "exqui", "version": 2, "sheets": [{"name": "S", "cells": {},
            "drawings": [{"image": "media/missing.png", "anchor": {"from": "A1", "size": [1, 1]}}]}],
        }))  # fmt: skip
    with pytest.raises(native.FileFormatError):
        native.load(str(path))
    with zipfile.ZipFile(tmp_path / "other.exqui", "w") as z:
        z.writestr("something.txt", "x")
    with pytest.raises(native.FileFormatError):
        native.load(str(tmp_path / "other.exqui"))
