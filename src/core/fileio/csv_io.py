# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""CSV import/export (one sheet).

Numbers/dates use the NumberLocale's separators; delimiter defaults to ';'
with a decimal comma. '=' text becomes a formula if it parses, else text.

Encodings: UTF-8 and UTF-16 (BOM, Excel's "Unicode Text") are detected;
others are chosen by the user from `guesses`. Always written as UTF-8, with
a BOM if read in another encoding (so Excel reads it as UTF-8).

Round trip (`read` + `save` with its `CsvFormat`) keeps delimiter, quoting,
BOM, line endings, and the exact text of unchanged cells ("007", "1.50").
"""

import csv
import functools
import io
import os
import unicodedata
from contextlib import suppress
from dataclasses import dataclass

from ..formula import ParseError
from ..model.sheet import DEFAULT_STYLE, Sheet, Style
from ..model.workbook import Workbook
from ..text.formatting import format_value
from ..text.localization import CANONICAL, NumberLocale
from ..text.userinput import to_raw
from . import gfile


def default_delimiter(loc: NumberLocale) -> str:
    return ";" if loc.decimal == "," else ","


@functools.lru_cache(maxsize=1)
def _sniff_dialect(sample: str) -> type[csv.Dialect] | None:
    """None if unclear."""
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        return None


DELIMITERS = (",", ";", "\t", "|")


def delimiters(text: str, loc: NumberLocale = CANONICAL) -> tuple[list[str], bool]:
    """(DELIMITERS ranked best first, whether the choice is clear).

    Fits: ≥90 % of records split into several fields. Clear: one fits, or
    only one of several gives equal field counts, or none occurs (one column).
    """
    sample = text[: 64 * 1024]
    fits = []  # (all records equal, share with several fields, delimiter)
    for delimiter in DELIMITERS:
        if delimiter not in sample:
            continue
        reader = csv.reader(io.StringIO(sample, newline=""), delimiter=delimiter)
        try:
            counts = [len(row) for _i, row in zip(range(200), reader, strict=False) if row]
        except csv.Error:
            continue
        if len(text) > len(sample) and len(counts) > 1:
            counts.pop()  # the cut sample may end inside a record
        if not counts:
            continue
        several = sum(1 for n in counts if n > 1) / len(counts)
        if several >= 0.9:
            fits.append((len(set(counts)) == 1, several, delimiter))
    fits.sort(key=lambda f: (not f[0], -f[1], DELIMITERS.index(f[2])))
    ranked = [f[2] for f in fits]
    found = _sniff_dialect(sample)
    fallback = found.delimiter if found else default_delimiter(loc)
    sniffed = [fallback] if fallback in DELIMITERS else []
    occurring = sorted((d for d in DELIMITERS if d in sample), key=lambda d: -sample.count(d))
    ranked = list(dict.fromkeys(ranked + occurring + sniffed + list(DELIMITERS)))
    if not fits:  # one column when no delimiter occurs, else unclear
        return ranked, not any(d in sample for d in DELIMITERS)
    clear = len(fits) == 1 or (fits[0][0] and not fits[1][0])
    return ranked, clear


def _rfc4180(delimiter: str, skipinitialspace: bool = False) -> type[csv.Dialect]:
    class Standard(csv.excel):
        pass

    Standard.delimiter = delimiter
    Standard.skipinitialspace = skipinitialspace
    return Standard


def _fit(text: str, dialect: type[csv.Dialect] | csv.Dialect) -> tuple[bool, int] | None:
    """Rates a dialect with (uneven widths, fields with edge quotes) of the sample.
    Lower is better, None if unparsable."""
    sample = text[: 64 * 1024]
    reader = csv.reader(io.StringIO(sample, newline=""), dialect)
    try:
        rows = [row for _i, row in zip(range(200), reader, strict=False) if row]
    except csv.Error:
        return None
    if len(text) > len(sample) and len(rows) > 1:
        rows.pop()  # may be cut mid-record
    stray = sum(1 for row in rows for f in row if f[:1] in "\"'" or f[-1:] in "\"'")
    return len({len(row) for row in rows}) > 1, stray


def dialect(text: str, delimiter: str) -> type[csv.Dialect]:
    """Sniffed dialect if it splits `text` better than RFC 4180 with `delimiter`."""
    sniffed = _sniff_dialect(text[: 64 * 1024])
    # unclear or for another delimiter
    if sniffed is None or sniffed.delimiter != delimiter:
        return _rfc4180(delimiter)
    standard = _rfc4180(delimiter, sniffed.skipinitialspace)
    if (sniffed.quotechar, sniffed.doublequote, sniffed.escapechar) == ('"', True, None):
        return standard
    fits = [(fit, i, d) for i, d in enumerate((standard, sniffed)) if (fit := _fit(text, d))]
    return min(fits, key=lambda f: f[:2])[2] if fits else standard


def preview_rows(text: str, delimiter: str, count: int) -> list[list[str]]:
    """First `count` records."""
    reader = csv.reader(io.StringIO(text, newline=""), dialect(text, delimiter))
    rows = []
    with suppress(csv.Error):
        for row in reader:
            rows.append(row)
            if len(rows) == count:
                break
    return rows


@dataclass(frozen=True, slots=True)
class CsvFormat:
    """Written layout of a CSV file, kept from the file read."""

    delimiter: str = ","
    quotechar: str = '"'
    doublequote: bool = True
    escapechar: str | None = None
    lineterminator: str = "\r\n"
    bom: bool = False
    final_newline: bool = True
    encoding: str = "utf-8"  # of the file read (saving always writes UTF-8)
    pad: bool = False  # every row has the same number of fields


def _line_ending(text: str) -> str:
    for ending in ("\r\n", "\n", "\r"):
        if ending in text:
            return ending
    return "\r\n"


# (codec, name) offered for non-UTF-8 files
ENCODINGS = (
    ("cp1252", "Windows-1252"),
    ("iso8859_15", "ISO-8859-15"),
    ("mac_roman", "Mac OS Roman"),
    ("cp1250", "Windows-1250"),
    ("iso8859_2", "ISO-8859-2"),
    ("cp1251", "Windows-1251"),
    ("koi8_r", "KOI8-R"),
    ("cp1253", "Windows-1253"),
    ("cp1254", "Windows-1254"),
    ("cp1257", "Windows-1257"),
    ("cp1255", "Windows-1255"),
    ("cp1256", "Windows-1256"),
    ("cp874", "Windows-874"),
    ("cp1258", "Windows-1258"),
    ("shift_jis", "Shift JIS"),
    ("euc_jp", "EUC-JP"),
    ("gb18030", "GB18030"),
    ("big5", "Big5"),
    ("euc_kr", "EUC-KR"),
    ("latin-1", "ISO-8859-1"),
)
ENCODING_NAMES = {"utf-16": "UTF-16", **dict(ENCODINGS)}
_USUAL = set("€£¥©®°±§µ¶·„“”‘’«»–—…¡¿")


def encoding_label(codec: str) -> str:
    """E.g. "Cyrillic (Windows-1251)"."""
    scripts = {
        "cp1252": _("Western"),
        "iso8859_15": _("Western"),
        "mac_roman": _("Western"),
        "latin-1": _("Western"),
        "cp1250": _("Central European"),
        "iso8859_2": _("Central European"),
        "cp1251": _("Cyrillic"),
        "koi8_r": _("Cyrillic"),
        "cp1253": _("Greek"),
        "cp1254": _("Turkish"),
        "cp1257": _("Baltic"),
        "cp1255": _("Hebrew"),
        "cp1256": _("Arabic"),
        "cp874": _("Thai"),
        "cp1258": _("Vietnamese"),
        "shift_jis": _("Japanese"),
        "euc_jp": _("Japanese"),
        "gb18030": _("Chinese, Simplified"),
        "big5": _("Chinese, Traditional"),
        "euc_kr": _("Korean"),
    }
    return _("{script} ({name})").format(script=scripts[codec], name=ENCODING_NAMES[codec])


def detect(data: bytes) -> str | None:
    """Encoding if certain (UTF-16 BOM, valid UTF-8), else None."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return "utf-8"


def _script(ch: str) -> str:
    """E.g. "LATIN", "CYRILLIC"; Japanese and Chinese both "CJK"."""
    word = unicodedata.name(ch, "?").split(" ", 1)[0].split("-", 1)[0]
    return "CJK" if word in ("CJK", "HIRAGANA", "KATAKANA", "HALFWIDTH") else word


def _oddness(text: str) -> float:
    """Implausibility of decoded text: non-ASCII controls/symbols/punctuation,
    half-width katakana, adjacent non-ASCII Latin letters (rare in real
    words) and script switches inside words ("Grьяe")."""
    odd = 0
    latin_before = False
    script_before = None
    for ch in text:
        latin = "\x80" <= ch <= "\u024f" and ch not in _USUAL
        odd += latin and latin_before
        latin_before = latin
        if ch.isalpha():
            script = _script(ch)
            odd += script_before is not None and script != script_before
            script_before = script
        else:
            script_before = None
        if ch >= "\x80" and ch not in _USUAL:
            if unicodedata.category(ch)[0] in "CSP" or "\uff61" <= ch <= "\uff9f":
                odd += 1
    return odd / max(1, len(text))


def guesses(data: bytes) -> list[str]:
    """Codecs of ENCODINGS that decode data, most plausible first."""
    limit = 64 * 1024
    sample = data[:limit]
    scored = []
    for i, (codec, _name) in enumerate(ENCODINGS):
        text = None
        # a cut sample may end inside a multi-byte character
        for end in (len(sample), len(sample) - 3) if len(data) > limit else (len(sample),):
            with suppress(UnicodeDecodeError):
                text = sample[:end].decode(codec)
                break
        if text is not None:
            scored.append((_oddness(text), i, codec))
    return [codec for _odd, _i, codec in sorted(scored)]


def decode(data: bytes, encoding: str) -> str:
    if encoding == "utf-8":
        return data.decode("utf-8-sig")
    return data.decode(encoding, errors="replace")


def read(
    target: gfile.Target,
    loc: NumberLocale = CANONICAL,
    encoding: str | None = None,
    delimiter: str | None = None,
) -> tuple[Workbook, CsvFormat]:
    """(workbook, format) of a CSV file, see `parse`."""
    return parse(gfile.read(target)[0], gfile.basename(target), loc, encoding, delimiter)


def parse(
    data: bytes,
    file_name: str,
    loc: NumberLocale = CANONICAL,
    encoding: str | None = None,
    delimiter: str | None = None,
) -> tuple[Workbook, CsvFormat]:
    """(workbook, format); the sheet is named after the file. `Sheet.source_text`
    keeps fields formatting would not reproduce. Missing encoding/delimiter:
    detected, else best guess."""
    bom = data.startswith(b"\xef\xbb\xbf")
    encoding = encoding or detect(data) or guesses(data)[0]
    text = decode(data, encoding)
    delimiter = delimiter or delimiters(text, loc)[0][0]
    chosen = dialect(text, delimiter)
    rows = list(csv.reader(io.StringIO(text, newline=""), chosen))
    widths = {len(row) for row in rows}
    fmt = CsvFormat(
        delimiter=chosen.delimiter,
        quotechar=chosen.quotechar or '"',
        doublequote=chosen.doublequote,
        escapechar=chosen.escapechar,
        lineterminator=_line_ending(text),
        bom=bom,
        final_newline=text.endswith(("\n", "\r")) or not text,
        pad=len(widths) == 1 and len(rows) > 1,
        encoding=encoding,
    )
    name = os.path.splitext(file_name)[0][:31] or "Sheet1"
    wb = Workbook()
    sheet = Sheet(name)
    wb.insert_sheet(sheet, 0)
    read_texts = {}
    for r, row in enumerate(rows):
        for c, field in enumerate(row):
            if not field:
                continue
            try:
                raw, number_format = to_raw(field, loc=loc)
            except ParseError:
                raw, number_format = "'" + field, None
            style = (
                DEFAULT_STYLE
                if number_format is None
                else DEFAULT_STYLE.with_(number_format=number_format)
            )
            wb.set_cell(sheet, r, c, raw, style)
            read_texts[(r, c)] = field
    for (r, c), field in read_texts.items():
        cell = sheet.cell(r, c)
        # a formula's result never shows as its text: kept without calculating
        if cell is not None and (cell.formula is not None or _shown(cell, loc) != field):
            sheet.source_text[(r, c)] = (cell.raw, cell.style.number_format, field)
    return wb, fmt


def load(target: gfile.Target, loc: NumberLocale = CANONICAL) -> Workbook:
    return read(target, loc)[0]


def _shown(cell, loc: NumberLocale) -> str:
    return format_value(cell.value, cell.style.number_format, loc)


def save(
    sheet: Sheet,
    target: gfile.Target,
    loc: NumberLocale = CANONICAL,
    delimiter: str | None = None,
    fmt: CsvFormat | None = None,
    etag: str | None = None,
) -> str | None:
    """Write displayed values (formulas as results), atomically; returns the
    new etag. With `fmt`: in that layout, unchanged cells keep their read
    text. With `etag`: see `gfile.replace`."""
    keep = fmt is not None
    fmt = fmt or CsvFormat(delimiter=delimiter or default_delimiter(loc))
    rows, cols = sheet.extent()
    out = io.StringIO(newline="")
    writer = csv.writer(
        out,
        delimiter=fmt.delimiter,
        quotechar=fmt.quotechar,
        doublequote=fmt.doublequote,
        escapechar=fmt.escapechar,
        lineterminator=fmt.lineterminator,
    )
    for r in range(rows):
        line = [_field(sheet, r, c, loc, keep) for c in range(cols)]
        if not fmt.pad:
            while line and line[-1] == "":
                line.pop()
        writer.writerow(line)
    text = out.getvalue()
    if not fmt.final_newline and text.endswith(fmt.lineterminator):
        text = text[: -len(fmt.lineterminator)]
    bom = fmt.bom or fmt.encoding != "utf-8"  # converted files: marked as UTF-8
    return gfile.replace(target, text.encode("utf-8-sig" if bom else "utf-8"), etag)


def _field(sheet: Sheet, r: int, c: int, loc: NumberLocale, keep: bool) -> str:
    cell = sheet.cell(r, c)
    if cell is None:
        return ""
    source = sheet.source_text.get((r, c)) if keep else None
    if source is not None and source[:2] == (cell.raw, cell.style.number_format):
        return source[2]  # unchanged since it was read
    return _shown(cell, loc)


_PLAIN = {name: getattr(DEFAULT_STYLE, name) for name in Style.__slots__}
_PLAIN.pop("number_format")  # kept: written as displayed


def lost_features(wb: Workbook, sheet: Sheet, fmt: CsvFormat | None = None) -> list[str]:
    """User-facing phrases for what saving `sheet` as CSV loses."""
    out = []
    if fmt is not None and fmt.encoding != "utf-8":
        name = ENCODING_NAMES.get(fmt.encoding, fmt.encoding)
        out.append(_("the {encoding} encoding (saved as UTF-8)").format(encoding=name))
    others = [s for s in wb.sheets if s is not sheet]
    if others:
        out.append(
            ngettext("{n} other sheet", "{n} other sheets", len(others)).format(n=len(others))
        )
    formulas = sum(
        1
        for (r, c), cell in sheet.cells.items()
        if cell.formula is not None
        and sheet.source_text.get((r, c), (None, None))[:2] != (cell.raw, cell.style.number_format)
    )
    if formulas:
        out.append(
            ngettext(
                "{n} formula (saved as its result)",
                "{n} formulas (saved as their results)",
                formulas,
            ).format(n=formulas)
        )
    if any(
        getattr(cell.style, name) != value
        for cell in sheet.cells.values()
        for name, value in _PLAIN.items()
        if name != "locked"
    ):
        out.append(_("cell formatting (fonts, colors, borders, alignment)"))
    if sheet.cols.sizes or sheet.rows.sizes:
        out.append(_("column widths and row heights"))
    if sheet.cols.hidden or sheet.rows.hidden:
        out.append(_("hidden rows and columns"))
    if sheet.freeze_rows or sheet.freeze_cols:
        out.append(_("frozen rows and columns"))
    parts = (
        (sheet.merges, _("merged cells")),
        (sheet.notes, _("notes")),
        (sheet.links, _("hyperlinks")),
        (sheet.conditional, _("conditional formatting")),
        (sheet.validation, _("data validation")),
        (sheet.tables, _("tables")),
        (sheet.autofilter or sheet.rows.filtered, _("filters")),
        (sheet.drawings, _("pictures and charts")),
        (wb.names or sheet.names, _("defined names")),
        (
            sheet.protection
            or wb.protection
            or any(cell.style.locked is not None for cell in sheet.cells.values()),
            _("protection"),
        ),
    )
    out.extend(label for present, label in parts if present)
    return out
