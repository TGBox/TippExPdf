"""Find a usable font for new text that should look like existing text."""

import logging
import os
import re
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from src.core.font_reuse import EmbeddedFontEncoder

log = logging.getLogger(__name__)

_SUBSET_PREFIX = re.compile(r"^[A-Z]{6}\+")
_NAME_SUFFIXES = ("psmt", "mt", "regular")
_FONT_EXTENSIONS = {".ttf", ".otf", ".ttc"}

# PyMuPDF span flags
FLAG_ITALIC = 2
FLAG_SERIF = 4
FLAG_MONO = 8
FLAG_BOLD = 16


def normalize_font_name(name: str) -> str:
    """Reduce a font name to a comparable key, e.g. 'ABCDEF+Arial-BoldMT' -> 'arialbold'."""
    key = re.sub(r"[^a-z0-9]", "", _SUBSET_PREFIX.sub("", name).lower())
    stripped = True
    while stripped:
        stripped = False
        for suffix in _NAME_SUFFIXES:
            if key.endswith(suffix) and len(key) > len(suffix):
                key = key[: -len(suffix)]
                stripped = True
    return key


def covers_text(font: pymupdf.Font, text: str) -> bool:
    """True if the font has a glyph for every character of ``text``."""
    return all(char.isspace() or font.has_glyph(ord(char)) for char in text)


_SANS_HINTS = ("sans", "arial", "helvet", "calibri", "carlito", "verdana", "segoe", "tahoma")
_SERIF_HINTS = ("serif", "times", "roman", "georgia", "cambria", "garamond", "book")
_MONO_HINTS = ("mono", "courier", "consol", "code")


def base14_font(name: str, flags: int) -> str:
    """Pick the closest built-in PDF font by font name, then by span flags."""
    key = normalize_font_name(name)
    if any(hint in key for hint in _MONO_HINTS):
        family = "co"
    elif any(hint in key for hint in _SANS_HINTS):
        family = "he"
    elif any(hint in key for hint in _SERIF_HINTS) or flags & FLAG_SERIF:
        family = "ti"
    elif flags & FLAG_MONO:
        family = "co"
    else:
        family = "he"
    bold = bool(flags & FLAG_BOLD) or "bold" in key
    italic = bool(flags & FLAG_ITALIC) or "italic" in key or "oblique" in key
    suffix = {(False, False): "", (True, False): "bo", (False, True): "it", (True, True): "bi"}[
        (bold, italic)
    ]
    if not suffix:
        return {"co": "cour", "ti": "tiro", "he": "helv"}[family]
    return family + suffix


# Display name -> PyMuPDF code of the fonts that are always available.
BUILTIN_FONTS = {
    f"{family}{style}": code
    for family, codes in (
        ("Helvetica", ("helv", "hebo", "heit", "hebi")),
        ("Times", ("tiro", "tibo", "tiit", "tibi")),
        ("Courier", ("cour", "cobo", "coit", "cobi")),
    )
    for style, code in zip(("", " Fett", " Kursiv", " Fett Kursiv"), codes, strict=True)
}


@dataclass(frozen=True)
class FontChoice:
    """Font to use for inserted text."""

    source: str  # "original", "system", "builtin" or "fallback"
    display_name: str
    refname: str  # resource name used on the page
    buffer: bytes | None = None  # font file to embed
    encoder: EmbeddedFontEncoder | None = None  # reuse a font already in the PDF


def system_font_dirs() -> list[Path]:
    home = Path.home()
    if sys.platform.startswith("win"):
        windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        return [windir / "Fonts", local / "Microsoft" / "Windows" / "Fonts"]
    if sys.platform == "darwin":
        return [Path("/System/Library/Fonts"), Path("/Library/Fonts"), home / "Library" / "Fonts"]
    return [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), home / ".fonts"]


class SystemFontIndex:
    """Lazily built map from normalized font names to installed font files."""

    def __init__(self, directories: list[Path] | None = None) -> None:
        self._directories = directories
        self._index: dict[str, Path] | None = None
        self._names: set[str] = set()
        self._lock = threading.Lock()

    def preload(self) -> None:
        """Build the index in a background thread, so the first lookup is fast."""
        threading.Thread(target=self.find, args=("",), daemon=True).start()

    def find(self, name: str) -> Path | None:
        with self._lock:
            if self._index is None:
                self._index = self._build()
            return self._index.get(normalize_font_name(name))

    def names(self) -> list[str]:
        """Names of all installed fonts, including the style, e.g. "Arial Bold"."""
        self.find("")  # makes sure the index is built
        return sorted(self._names, key=str.casefold)

    def _build(self) -> dict[str, Path]:
        index: dict[str, Path] = {}
        directories = system_font_dirs() if self._directories is None else self._directories
        for directory in directories:
            if not directory.is_dir():
                continue
            for path in directory.rglob("*"):
                if path.suffix.lower() not in _FONT_EXTENSIONS:
                    continue
                try:
                    font_name = pymupdf.Font(fontfile=str(path)).name
                except (pymupdf.mupdf.FzErrorBase, RuntimeError, ValueError):
                    log.debug("Skipping unreadable font %s", path)
                    continue
                if font_name:
                    self._names.add(font_name)
                for key in (normalize_font_name(font_name), normalize_font_name(path.stem)):
                    index.setdefault(key, path)
        return index


system_fonts = SystemFontIndex()
