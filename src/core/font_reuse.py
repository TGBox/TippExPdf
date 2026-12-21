"""Write new text with a font that is already embedded in the PDF, glyph for glyph.

Most PDFs (Word, LibreOffice, browsers) embed only a subset of each font, with a
private encoding. Such fonts cannot be loaded as normal fonts, but their ToUnicode
table tells which code draws which character. If every character of the new text
already occurs in the subset, the text can be written with the original font
resource, so it looks exactly like the surrounding text.
"""

import re
from dataclasses import dataclass

import pymupdf

_HEX = r"<([0-9A-Fa-f]+)>"
_BFCHAR_BLOCK = re.compile(r"beginbfchar(.*?)endbfchar", re.DOTALL)
_BFRANGE_BLOCK = re.compile(r"beginbfrange(.*?)endbfrange", re.DOTALL)
_CODESPACE = re.compile(r"begincodespacerange\s*" + _HEX)
_PAIR = re.compile(_HEX + r"\s*" + _HEX)
_RANGE = re.compile(_HEX + r"\s*" + _HEX + r"\s*(?:" + _HEX + r"|\[([^\]]*)\])")


def _utf16(hex_text: str) -> str:
    try:
        return bytes.fromhex(hex_text).decode("utf-16-be")
    except (ValueError, UnicodeDecodeError):
        return ""


@dataclass(frozen=True)
class EmbeddedFontEncoder:
    """Maps Unicode characters to the codes of one embedded font."""

    xref: int
    code_bytes: int  # 1 for simple fonts, 2 for CID fonts
    codes: dict[str, int]  # character -> code
    widths: dict[int, float]  # code -> advance width in 1/1000 em
    default_width: float

    def can_encode(self, text: str) -> bool:
        return all(char in self.codes for char in text)

    def encode(self, text: str) -> bytes:
        return b"".join(self.codes[char].to_bytes(self.code_bytes, "big") for char in text)

    def text_width(self, text: str, size: float) -> float:
        units = sum(self.widths.get(self.codes[char], self.default_width) for char in text)
        return units * size / 1000


def parse_to_unicode(cmap: str) -> tuple[int, dict[str, int]]:
    """Return (code length in bytes, character -> code) from a ToUnicode CMap."""
    match = _CODESPACE.search(cmap)
    code_bytes = len(match.group(1)) // 2 if match else 1
    codes: dict[str, int] = {}

    def add(code: int, text: str) -> None:
        if len(text) == 1:  # ignore ligatures such as "fi"
            codes.setdefault(text, code)

    for block in _BFCHAR_BLOCK.findall(cmap):
        for src, dst in _PAIR.findall(block):
            add(int(src, 16), _utf16(dst))
    for block in _BFRANGE_BLOCK.findall(cmap):
        for low, high, dst, dst_array in _RANGE.findall(block):
            first, last = int(low, 16), int(high, 16)
            if dst_array:
                for offset, item in enumerate(re.findall(_HEX, dst_array)):
                    add(first + offset, _utf16(item))
            elif dst:
                start = _utf16(dst)
                if len(start) == 1:
                    for offset in range(last - first + 1):
                        add(first + offset, chr(ord(start) + offset))
    return code_bytes, codes


def _numbers(text: str) -> list[float]:
    return [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", text)]


def _cid_widths(w_array: str) -> dict[int, float]:
    """Parse a CID font /W array: ``c [w1 w2 ...]`` or ``c_first c_last w``."""
    widths: dict[int, float] = {}
    tokens = re.findall(r"\[[^\]]*\]|-?\d+(?:\.\d+)?", w_array.strip()[1:-1])
    i = 0
    while i < len(tokens):
        start = int(float(tokens[i]))
        if i + 1 < len(tokens) and tokens[i + 1].startswith("["):
            for offset, width in enumerate(_numbers(tokens[i + 1])):
                widths[start + offset] = width
            i += 2
        elif i + 2 < len(tokens):
            for cid in range(start, int(float(tokens[i + 1])) + 1):
                widths[cid] = float(tokens[i + 2])
            i += 3
        else:
            break
    return widths


def _resolve(doc: pymupdf.Document, xref: int, key: str) -> str:
    """Value of a key, following an indirect reference to its object."""
    kind, value = doc.xref_get_key(xref, key)
    if kind == "xref":
        return doc.xref_object(int(value.split()[0]), compressed=True)
    return value


def _number(doc: pymupdf.Document, xref: int, key: str, default: float) -> float:
    kind, value = doc.xref_get_key(xref, key)
    try:
        return float(value) if kind in ("int", "float") else default
    except ValueError:
        return default


def load_encoder(doc: pymupdf.Document, xref: int) -> EmbeddedFontEncoder | None:
    """Build an encoder for the font object ``xref``, or None if that is not possible."""
    kind, value = doc.xref_get_key(xref, "ToUnicode")
    if kind != "xref":
        return None
    try:
        cmap = doc.xref_stream(int(value.split()[0])).decode("latin-1")
    except (TypeError, ValueError):
        return None
    code_bytes, codes = parse_to_unicode(cmap)
    if not codes:
        return None

    subtype = doc.xref_get_key(xref, "Subtype")[1]
    widths: dict[int, float] = {}
    default_width = 0.0
    if subtype == "/Type0":
        if doc.xref_get_key(xref, "Encoding")[1] not in ("/Identity-H",):
            return None  # vertical or custom CMaps are not supported
        kind, value = doc.xref_get_key(xref, "DescendantFonts")
        array = _resolve(doc, xref, "DescendantFonts") if kind == "xref" else value
        refs = re.findall(r"(\d+) 0 R", array)
        if not refs:
            return None
        descendant = int(refs[0])
        default_width = _number(doc, descendant, "DW", 1000)
        w_array = _resolve(doc, descendant, "W")
        if w_array.startswith("["):
            widths = _cid_widths(w_array)
    else:
        first_char = int(_number(doc, xref, "FirstChar", 0))
        for offset, width in enumerate(_numbers(_resolve(doc, xref, "Widths"))):
            widths[first_char + offset] = width
    return EmbeddedFontEncoder(xref, code_bytes, codes, widths, default_width)


def add_font_resource(doc: pymupdf.Document, page: pymupdf.Page, xref: int) -> str | None:
    """Make font ``xref`` available on the page under a new name and return that name."""
    name = f"TxR{xref}"
    kind, value = doc.xref_get_key(page.xref, "Resources")
    if kind == "xref":
        target, path = int(value.split()[0]), "Font"
    elif kind == "dict":
        target, path = page.xref, "Resources/Font"
    else:
        return None  # inherited resources: not supported
    font_kind, font_value = doc.xref_get_key(target, path)
    if font_kind == "xref":  # the font dictionary itself is an indirect object
        doc.xref_set_key(int(font_value.split()[0]), name, f"{xref} 0 R")
    else:
        doc.xref_set_key(target, f"{path}/{name}", f"{xref} 0 R")
    return name


def append_text(
    doc: pymupdf.Document,
    page: pymupdf.Page,
    encoder: EmbeddedFontEncoder,
    text: str,
    origin: tuple[float, float],
    size: float,
    color: tuple[float, float, float],
) -> bool:
    """Write ``text`` with the embedded font at ``origin`` (unrotated page coordinates)."""
    resource = add_font_resource(doc, page, encoder.xref)
    if resource is None:
        return False
    page.wrap_contents()  # isolate the existing content's graphics state
    point = pymupdf.Point(origin) * ~page.transformation_matrix
    r, g, b = color
    stream = (
        f"q BT /{resource} {size:g} Tf {r:g} {g:g} {b:g} rg "
        f"1 0 0 1 {point.x:g} {point.y:g} Tm <{encoder.encode(text).hex()}> Tj ET Q"
    ).encode()
    stream_xref = doc.get_new_xref()
    doc.update_object(stream_xref, "<<>>")
    doc.update_stream(stream_xref, stream)
    contents = " ".join(f"{x} 0 R" for x in page.get_contents())
    doc.xref_set_key(page.xref, "Contents", f"[{contents} {stream_xref} 0 R]")
    return True
