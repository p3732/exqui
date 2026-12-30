# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""ODF data styles <-> Excel format codes.

Each code section becomes a style; the last one, used by cells, maps to the
others through style:map conditions (value()>=0, …), as LibreOffice does.
"""

import locale
import re
from xml.sax.saxutils import escape, quoteattr

from ...text.formatting import GENERAL, TEXT
from .common import attr, local_name, q

# Excel color names <-> ODF colors
_COLORS = {
    "black": "#000000",
    "white": "#ffffff",
    "red": "#ff0000",
    "green": "#00ff00",
    "blue": "#0000ff",
    "yellow": "#ffff00",
    "magenta": "#ff00ff",
    "cyan": "#00ffff",
}
_COLOR_NAMES = {v: k.capitalize() for k, v in _COLORS.items()}
_PLAIN_LITERAL = set(" -/:()")
_PLAIN_IN_DATES = _PLAIN_LITERAL | set(",.")  # "dd.mm.yyyy", "mmmm d, yyyy"
_DATA_STYLES = (
    "number-style",
    "currency-style",
    "percentage-style",
    "date-style",
    "time-style",
    "boolean-style",
    "text-style",
)


# Windows language ids (the 407 of [$€-407]) <-> ODF number:language/number:country
_LOCALES = {
    lcid: name.split("@", 1)[0].split(".", 1)[0]
    for lcid, name in sorted(locale.windows_locale.items())
}
_LCIDS: dict[str, int] = {}
for _lcid, _name in _LOCALES.items():
    _LCIDS.setdefault(_name, _lcid)  # the lowest id where several share a locale


def _locale_attrs(lcid_hex: str) -> str:
    """number:language/number:country attributes for a hex language id, or ""."""
    try:
        name = _LOCALES.get(int(lcid_hex, 16) & 0xFFFF, "")
    except ValueError:
        return ""
    language, _sep, country = name.partition("_")
    if not language:
        return ""
    attrs = f" number:language={quoteattr(language)}"
    return attrs + (f" number:country={quoteattr(country)}" if country else "")


def _currency_tag(symbol: str, element) -> str:
    """[$€-407] for a currency symbol with language and country, [$€] without."""
    language = attr(element, "number:language") or ""
    country = attr(element, "number:country") or ""
    lcid = _LCIDS.get(f"{language}_{country}" if country else language)
    if not symbol or any(ch in symbol for ch in "-[]"):
        return _literal(symbol)
    return f"[${symbol}]" if lcid is None else f"[${symbol}-{lcid:X}]"


def is_data_style(element) -> bool:
    return element.tag.startswith(q("number:")[:-1]) and local_name(element.tag) in _DATA_STYLES


# ------------------------------------------------------------------ reading


def _literal(value: str, plain: set[str] = _PLAIN_LITERAL) -> str:
    if not value:
        return ""
    if all(ch in plain for ch in value):
        return value
    return '"' + value.replace('"', "") + '"'


def _digits(element, scientific: bool = False) -> str:
    places = attr(element, "number:decimal-places")
    min_places = attr(element, "number:min-decimal-places")
    min_int = int(attr(element, "number:min-integer-digits", "1") or 0)
    grouping = attr(element, "number:grouping") == "true"
    integer = "0" * min_int or "#"
    if grouping:
        integer = integer.rjust(4, "#")
        integer = integer[:-3] + "," + integer[-3:]
    if places is None:
        decimals = ""
    else:
        n = int(places or 0)
        m = n if min_places is None else min(int(min_places or 0), n)
        decimals = "0" * m + "#" * (n - m)
    code = integer + ("." + decimals if decimals else "")
    factor = attr(element, "number:display-factor")
    if factor:
        try:
            thousands = round(len(str(int(float(factor)))) - 1) // 3
        except ValueError:
            thousands = 0
        code += "," * thousands
    if scientific:
        exp = int(attr(element, "number:min-exponent-digits", "2") or 2)
        code += "E+" + "0" * max(1, exp)
    return code


def _date_part(name: str, element, elapsed: bool) -> str:
    long = attr(element, "number:style") == "long"
    textual = attr(element, "number:textual") == "true"
    if name == "year":
        return "yyyy" if long else "yy"
    if name == "month":
        if textual:
            return "mmmm" if long else "mmm"
        return "mm" if long else "m"
    if name == "day":
        return "dd" if long else "d"
    if name == "day-of-week":
        return "dddd" if long else "ddd"
    if name == "hours":
        code = "hh" if long else "h"
        return f"[{code}]" if elapsed else code
    if name == "minutes":
        return "mm" if long else "m"
    if name == "seconds":
        code = "ss" if long else "s"
        places = int(attr(element, "number:decimal-places", "0") or 0)
        return code + ("." + "0" * places if places else "")
    if name == "am-pm":
        return "AM/PM"
    return ""


def _section(element) -> tuple[str, str | None]:
    """(code without color and condition, Excel color name or None) of one style."""
    kind = local_name(element.tag)
    elapsed = attr(element, "number:truncate-on-overflow") == "false"
    out: list[str] = []
    color = None
    general = False
    for child in element:
        name = local_name(child.tag)
        if child.tag == q("style:text-properties"):
            color = _COLOR_NAMES.get((attr(child, "fo:color") or "").lower())
        elif name == "number":
            if attr(child, "number:decimal-places") is None and kind == "number-style":
                general = True
                out.append(GENERAL)
            else:
                out.append(_digits(child))
        elif name == "scientific-number":
            out.append(_digits(child, scientific=True))
        elif name == "fraction":
            out.append("0.00")  # Exqui shows fractions as decimals
        elif name == "text":
            value = child.text or ""
            if kind == "percentage-style" and "%" in value:
                pre, _pct, post = value.partition("%")
                out.append(_literal(pre) + "%" + _literal(post))
            elif kind in ("date-style", "time-style") and not (
                value.startswith(".") and out and out[-1].startswith("s")
            ):  # "." after seconds starts a fraction
                out.append(_literal(value, _PLAIN_IN_DATES))
            else:
                out.append(_literal(value))
        elif name == "currency-symbol":
            out.append(_currency_tag(child.text or "", child))
        elif name == "text-content":
            out.append(TEXT)
        elif name == "fill-character":  # ODF 1.3; loext: from older LibreOffice
            out.append("*" + ((child.text or " ")[:1]))
        elif name == "boolean":
            out.append(GENERAL)
        elif name in (
            "year",
            "month",
            "day",
            "day-of-week",
            "hours",
            "minutes",
            "seconds",
            "am-pm",
        ):
            out.append(_date_part(name, child, elapsed))
            elapsed = elapsed and name != "hours"
    code = "".join(out)
    if general and code != GENERAL:
        code = code.replace(GENERAL, "0.##########")  # literals around General
    return code or GENERAL, color


_CONDITION = re.compile(r"value\(\)\s*(<=|>=|<>|!=|<|>|=)\s*(-?[\d.]+(?:[eE][+-]?\d+)?)")


def to_code(name: str, styles: dict, depth: int = 0) -> str:
    """Excel code of data style `name` in {name: element}; General if unknown."""
    element = styles.get(name)
    if element is None:
        return GENERAL
    code, color = _section(element)
    main = (f"[{color}]" if color else "") + code
    maps = []
    for child in element:
        if child.tag != q("style:map") or depth > 2:
            continue
        m = _CONDITION.fullmatch((attr(child, "style:condition") or "").replace(" ", ""))
        target = attr(child, "style:apply-style-name")
        if m is None or target not in styles:
            continue
        op = "<>" if m.group(1) == "!=" else m.group(1)
        maps.append((op + m.group(2), to_code(target, styles, depth + 1)))
    if not maps:
        return main
    conditions = [c for c, _ in maps]
    sections = [s for _, s in maps]
    if conditions in ([">=0"], [">0"]):
        return f"{sections[0]};{main}"
    if conditions == [">0", "<0"]:
        return f"{sections[0]};{sections[1]};{main}"
    if conditions == [">0", "<0", "=0"]:
        return f"{sections[0]};{sections[1]};{sections[2]};{main}"
    out = [f"[{c}]{s}" for c, s in maps[:2]]
    return ";".join([*out, main])


# ------------------------------------------------------------------ writing

_TOKEN = re.compile(r'"[^"]*"?|\\.|\[[^\]]*\]?|[_*].|.', re.DOTALL)
_DATE_TOKEN = re.compile(
    r"yyyy|yy|mmmmm|mmmm|mmm|mm|m|dddd|ddd|dd|d|hh|h|ss|s|am/pm|a/p", re.IGNORECASE
)


def _split_sections(code: str) -> list[str]:
    sections, current = [], []
    for tok in _TOKEN.findall(code):
        if tok == ";":
            sections.append("".join(current))
            current = []
        else:
            current.append(tok)
    sections.append("".join(current))
    return sections


class _Parsed:
    def __init__(self):
        self.color: str | None = None
        self.condition: str | None = None
        self.elapsed = False
        # (kind, text): literal, code, elapsed, currency ("€-407": symbol and language id)
        self.items: list[tuple[str, str]] = []


def _parse(section: str) -> _Parsed:
    out = _Parsed()
    for tok in _TOKEN.findall(section):
        if tok.startswith('"'):
            out.items.append(("literal", tok[1:].rstrip('"') if len(tok) > 1 else ""))
        elif tok.startswith("\\") and len(tok) == 2:
            out.items.append(("literal", tok[1]))
        elif tok.startswith("_") and len(tok) == 2:
            out.items.append(("literal", " "))
        elif tok.startswith("*") and len(tok) == 2:
            out.items.append(("literal", _FILL + tok[1]))
        elif tok.startswith("["):
            inner = tok[1:-1]
            low = inner.lower()
            if low in _COLORS:
                out.color = _COLORS[low]
            elif re.fullmatch(r"(<=|>=|<>|<|>|=)\s*-?[\d.]+", inner):
                out.condition = inner.replace(" ", "")
            elif re.fullmatch(r"[hms]+", low):
                out.items.append(("elapsed", low))
                out.elapsed = True
            elif inner.startswith("$") and inner[1:].split("-", 1)[0]:
                out.items.append(("currency", inner[1:]))  # [$-407] alone: dropped
        else:
            out.items.append(("code", tok))
    return out


def _is_date(parsed: _Parsed) -> bool:
    if parsed.elapsed:
        return True
    plain = "".join(t for k, t in parsed.items if k == "code").lower()
    if any(ch in plain for ch in "ydhs"):
        return True
    return "m" in plain and "0" not in plain and "#" not in plain


_FILL = "\x00"  # in literals: the next character fills the cell (Excel's "*")


def _symbol(kind: str, value: str) -> str:
    """Text of an item: a currency's symbol without its language id."""
    return value.split("-", 1)[0] if kind == "currency" else value


def _items_xml(items: list[tuple[str, str]]) -> str:
    """number:text elements, currencies as number:currency-symbol."""
    out, text = [], []
    for kind, value in items:
        if kind != "currency":
            text.append(value)
            continue
        out.append(_text("".join(text)))
        text = []
        symbol, _sep, lcid = value.partition("-")
        out.append(
            f"<number:currency-symbol{_locale_attrs(lcid) if lcid else ''}>"
            f"{escape(symbol)}</number:currency-symbol>"
        )
    out.append(_text("".join(text)))
    return "".join(out)


def _text(value: str) -> str:
    """number:text elements, fill markers as number:fill-character."""
    out = []
    for i, part in enumerate(value.split(_FILL)):
        if i:
            out.append(f"<number:fill-character>{escape(part[:1])}</number:fill-character>")
            part = part[1:]
        if part:
            out.append(f"<number:text>{escape(part)}</number:text>")
    return "".join(out)


def _date_elements(parsed: _Parsed) -> tuple[str, bool]:
    """(child elements, has a date part)."""
    # merge code characters, then split into date tokens
    merged: list[tuple[str, str]] = []
    for kind, value in parsed.items:
        if kind == "currency":
            kind, value = "literal", _symbol(kind, value)
        if kind == "code" and merged and merged[-1][0] == "code":
            merged[-1] = ("code", merged[-1][1] + value)
        else:
            merged.append((kind, value))
    parts: list[tuple[str, str]] = []
    for kind, value in merged:
        if kind != "code":
            parts.append((kind, value))
            continue
        pos = 0
        for m in _DATE_TOKEN.finditer(value):
            if m.start() > pos:
                parts.append(("literal", value[pos : m.start()]))
            parts.append(("date", m.group()))
            pos = m.end()
        if pos < len(value):
            parts.append(("literal", value[pos:]))
    out: list[str] = []
    has_date = False
    words = [(k, v.lower()) for k, v in parts]
    for i, (kind, value) in enumerate(words):
        if kind == "literal":
            out.append(_text(parts[i][1]))
            continue
        if kind == "elapsed":
            unit = value[0]
            long = ' number:style="long"' if len(value) > 1 else ""
            tag = {"h": "hours", "m": "minutes", "s": "seconds"}[unit]
            out.append(f"<number:{tag}{long}/>")
            continue
        long = ' number:style="long"'
        if value in ("yyyy", "yy"):
            has_date = True
            out.append(f"<number:year{long if value == 'yyyy' else ''}/>")
        elif value.startswith("m") and len(value) <= 2 and _is_minute(words, i):
            out.append(f"<number:minutes{long if value == 'mm' else ''}/>")
        elif value.startswith("m"):
            has_date = True
            textual = ' number:textual="true"' if len(value) >= 3 else ""
            style = long if value in ("mm", "mmmm") else ""
            out.append(f"<number:month{style}{textual}/>")
        elif value in ("dddd", "ddd"):
            has_date = True
            out.append(f"<number:day-of-week{long if value == 'dddd' else ''}/>")
        elif value.startswith("d"):
            has_date = True
            out.append(f"<number:day{long if value == 'dd' else ''}/>")
        elif value.startswith("h"):
            out.append(f"<number:hours{long if value == 'hh' else ''}/>")
        elif value.startswith("s"):
            places = _second_places(parts, i)
            extra = f' number:decimal-places="{places}"' if places else ""
            out.append(f"<number:seconds{long if value == 'ss' else ''}{extra}/>")
        elif value in ("am/pm", "a/p"):
            out.append("<number:am-pm/>")
    return "".join(out), has_date


def _second_places(parts: list, i: int) -> int:
    """Consumes seconds' decimal places written as literal ".00"."""
    if i + 1 < len(parts) and parts[i + 1][0] == "literal":
        m = re.match(r"\.(0+)", parts[i + 1][1])
        if m:
            parts[i + 1] = ("literal", parts[i + 1][1][m.end() :])
            return len(m.group(1))
    return 0


def _is_minute(words: list, i: int) -> bool:
    def near(seq):
        return next((v for k, v in seq if k in ("date", "elapsed") and v.strip()), "")

    previous = near(reversed(words[:i]))
    following = near(words[i + 1 :])
    return previous.lstrip("[").startswith("h") or following.lstrip("[").startswith("s")


_NUMBER = re.compile(
    r"(?P<int>[0#?,]*[0#?][0#?,]*|)(?:\.(?P<dec>[0#?]*))?(?P<exp>[Ee][+-](?P<expdigits>[0#]+))?"
)


def _number_elements(parsed: _Parsed) -> tuple[str, str]:
    """(child elements, style kind) of a number section."""
    items = parsed.items

    def digit(i: int) -> bool:
        return i < len(items) and items[i][0] == "code" and items[i][1] in "0#?"

    start = next(
        (
            i
            for i, (k, v) in enumerate(items)
            if digit(i) or (k == "code" and v == "." and digit(i + 1))
        ),
        None,
    )
    kind = "number-style"
    if any(k == "code" and v == "%" for k, v in items):
        kind = "percentage-style"
    if start is None:
        return _text("".join(_symbol(k, v) for k, v in items)), kind
    if kind == "number-style" and any(k == "currency" for k, _v in items):
        kind = "currency-style"
    end = start
    while end < len(items) and items[end][0] == "code" and items[end][1] in "0#?.,":
        end += 1
    if (
        end + 2 < len(items)
        and items[end][1] in "Ee"
        and items[end + 1][1] in "+-"
        and items[end + 2][1] in "0#"
    ):
        end += 2
        while end < len(items) and items[end][0] == "code" and items[end][1] in "0#":
            end += 1
    code = "".join(v for _k, v in items[start:end])
    return _items_xml(items[:start]) + _digits_element(code) + _items_xml(items[end:]), kind


def _digits_element(code: str) -> str:
    m = _NUMBER.fullmatch(code)
    if m is None:
        return '<number:number number:min-integer-digits="1"/>'
    integer = m.group("int") or ""
    scale = len(integer) - len(integer.rstrip(","))
    integer = integer.rstrip(",")
    grouping = "," in integer
    min_int = integer.count("0")
    decimals = m.group("dec") or ""
    places, min_places = len(decimals), decimals.count("0")
    attrs = (
        f' number:decimal-places="{places}" number:min-decimal-places="{min_places}"'
        f' number:min-integer-digits="{min_int}"'
    )
    if grouping:
        attrs += ' number:grouping="true"'
    if scale:
        attrs += f' number:display-factor="{1000**scale}"'
    if m.group("exp"):
        exp = len(m.group("expdigits"))
        return f'<number:scientific-number{attrs} number:min-exponent-digits="{exp}"/>'
    return f"<number:number{attrs}/>"


def _style_xml(name: str, section: str, maps: list[tuple[str, str]]) -> str:
    """Data style element of one section; maps: (condition, style name)."""
    parsed = _parse(section)
    texts = [v for k, v in parsed.items if k == "code"]
    if "@" in texts:
        tag = "number:text-style"
        body = "".join(
            "<number:text-content/>" if (k == "code" and v == "@") else _text(_symbol(k, v))
            for k, v in parsed.items
        )
    elif "".join(texts).strip().lower() == "general" or not section.strip():
        tag = "number:number-style"
        body = '<number:number number:min-integer-digits="1"/>'
    elif _is_date(parsed):
        body, has_date = _date_elements(parsed)
        tag = "number:date-style" if has_date else "number:time-style"
    else:
        body, kind = _number_elements(parsed)
        if "<number:number" not in body and "<number:scientific" not in body:
            # only literal text: a number style
            tag = "number:number-style"
        else:
            tag = "number:" + kind
    extra = ""
    if tag == "number:time-style" and parsed.elapsed:
        extra = ' number:truncate-on-overflow="false"'
    color = f'<style:text-properties fo:color="{parsed.color}"/>' if parsed.color else ""
    mapped = "".join(
        f"<style:map style:condition={quoteattr('value()' + cond)}"
        f" style:apply-style-name={quoteattr(target)}/>"
        for cond, target in maps
    )
    return f"<{tag} style:name={quoteattr(name)}{extra}>{color}{body}{mapped}</{tag}>"


def to_styles(code: str, name: str) -> list[str]:
    """Data style elements for a format code; the one named `name` last."""
    sections = _split_sections(code)
    if len(sections) == 1:
        return [_style_xml(name, sections[0], [])]
    conditions = [_parse(s).condition for s in sections]
    if any(conditions):
        mapped = [(c, s) for c, s in zip(conditions[:-1], sections[:-1], strict=True) if c]
        main = sections[-1]
    elif len(sections) == 2:
        mapped, main = [(">=0", sections[0])], sections[1]
    elif len(sections) == 3:
        mapped, main = [(">0", sections[0]), ("<0", sections[1])], sections[2]
    else:
        mapped = [(">0", sections[0]), ("<0", sections[1]), ("=0", sections[2])]
        main = sections[3]
    out, maps = [], []
    for i, (cond, section) in enumerate(mapped):
        part = f"{name}P{i}"
        out.append(_style_xml(part, _without_condition(section), []))
        maps.append((cond, part))
    out.append(_style_xml(name, _without_condition(main), maps))
    return out


def _without_condition(section: str) -> str:
    return re.sub(r"\[(<=|>=|<>|<|>|=)\s*-?[\d.]+\]", "", section)


def value_type(code: str) -> str:
    """ODF value type for numbers in this format: date, time, percentage or float."""
    first = _split_sections(code)[0]
    parsed = _parse(first)
    if _is_date(parsed):
        return "date" if _date_elements(parsed)[1] else "time"
    if any(k == "code" and v == "%" for k, v in parsed.items):
        return "percentage"
    return "float"
