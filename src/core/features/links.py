"""Cell hyperlinks (GTK-free).

Sheet.links is {(row, col): Link}; like notes, links belong to the position
(core.positions) and survive clearing contents. A target is a URI or an
in-workbook place as in Excel's HYPERLINK(): '#Sheet2!B3',
"#'My Sheet'!A1:C4", '#B3' (same sheet), '#Name'. HYPERLINK() formula cells
are links too.

Only OPEN_SCHEMES are opened; other schemes (file:, smb:, app URIs) are kept
and exported but never opened, so crafted workbooks can't launch local files.
"""

from dataclasses import dataclass, replace
from urllib.parse import urlsplit

from ..formula import ParseError, parse_formula, to_formula
from ..formula.evaluator import Context, evaluate
from ..formula.nodes import Area, Call, Name, Ref
from ..model.address import Range
from ..model.values import CellError
from .names import lookup, name_range

OPEN_SCHEMES = ("http", "https", "mailto")
# Excel's "Hyperlink" cell style colour
LINK_FG = "#0563c1"


@dataclass(frozen=True, slots=True)
class Link:
    target: str
    tooltip: str = ""

    @property
    def internal(self) -> bool:
        return self.target.startswith("#")

    def to_data(self):
        """.exqui JSON: the target, or {"target", "tooltip"} if there is a tooltip."""
        return {"target": self.target, "tooltip": self.tooltip} if self.tooltip else self.target

    @classmethod
    def from_data(cls, data) -> Link:
        if isinstance(data, str):
            return cls(data)
        return cls(str(data.get("target", "")), str(data.get("tooltip", "")))


def normalized(target: str) -> str:
    """User input -> link target: adds https:// (www.…, example.com), mailto:
    (e-mail) or '#' (cell references)."""
    target = target.strip()
    if not target or target.startswith("#"):
        return target
    scheme = urlsplit(target).scheme
    if scheme and len(scheme) > 1:  # 'C:' is a drive letter, not a scheme
        return target
    if target.casefold().startswith("www."):
        return "https://" + target
    if "@" in target and " " not in target and "/" not in target:
        return "mailto:" + target
    # not names: plain words would turn into links
    if isinstance(_place(target), (Ref, Area)):
        return "#" + target
    if "." in target and " " not in target:
        return "https://" + target  # example.com
    return target


def _place(text: str):
    """Parse 'Sheet!A1', 'A1:B2' or a name; None otherwise."""
    try:
        tree = parse_formula("=" + text)
    except ParseError:
        return None
    return tree if isinstance(tree, (Ref, Area, Name)) else None


def opens_externally(target: str) -> bool:
    return urlsplit(target).scheme.casefold() in OPEN_SCHEMES


def resolve(wb, sheet, target: str):
    """(sheet, Range) of an internal '#…' target (unqualified refs relative to
    `sheet`); raises ValueError with a user-facing message."""
    place = _place(target[1:]) if target.startswith("#") else None
    if place is None:
        raise ValueError(
            _("“{target}” is not a cell, range or name in this workbook").format(target=target[1:])
        )
    if isinstance(place, Name):
        defined = lookup(wb, sheet, place.name, place.sheet)
        found = name_range(wb, defined) if defined is not None else None
        if found is None:
            raise ValueError(
                _("The name “{name}” does not refer to a range").format(name=place.name)
            )
        return found
    if place.sheet_end is not None:
        raise ValueError(_("Links cannot point to several sheets"))
    target_sheet = sheet if place.sheet is None else wb.sheet_by_name(place.sheet)
    if target_sheet is None:
        raise ValueError(_("The sheet “{sheet}” does not exist").format(sheet=place.sheet))
    rng = place.range if isinstance(place, Area) else Range.cell(place.row, place.col)
    return target_sheet, rng


def link_at(wb, sheet, r: int, c: int) -> Link | None:
    """The cell's own link, or its HYPERLINK() formula's target."""
    link = sheet.links.get((r, c))
    if link is not None:
        return link
    cell = sheet.cell(r, c)
    tree = None if cell is None else cell.formula
    if isinstance(tree, Call) and tree.name == "HYPERLINK" and tree.args:
        value = evaluate(tree.args[0], Context(wb, sheet, r, c))
        if isinstance(value, str) and value:
            return Link(value)
        if value is not None and not isinstance(value, CellError):
            return Link(str(value))
    return None


def with_link_look(style, add: bool):
    """style with (add) or without the hyperlink look."""
    if add:
        return style.with_(fg=style.fg or LINK_FG, underline=True)
    if style.fg == LINK_FG and style.underline:
        return style.with_(fg=None, underline=False)
    return style


def rewrite_target(target: str, shift) -> str:
    """Internal target with shift(tree) applied, so it follows renames,
    row/column changes and moves (unlike Excel). Other targets unchanged."""
    if not target.startswith("#"):
        return target
    try:
        tree = parse_formula("=" + target[1:])
    except ParseError:
        return target
    new = shift(tree)
    return target if new == tree else "#" + to_formula(new)[1:]


def rewrite_drawing_links(drawings: list, shift) -> list:
    """Drawings with rewrite_target applied to their links."""
    return [
        d
        if d.link is None
        else replace(d, link=Link(rewrite_target(d.link.target, shift), d.link.tooltip))
        for d in drawings
    ]


def rewrite_links(items: dict, shift) -> dict:
    """{position: Link} with rewrite_target applied (same dict if unchanged)."""
    changed = {}
    for pos, link in items.items():
        target = rewrite_target(link.target, shift)
        if target != link.target:
            changed[pos] = Link(target, link.tooltip)
    return {**items, **changed} if changed else items
