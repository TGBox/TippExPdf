"""Line icons for menus and toolbar, drawn from inline SVG so they follow the theme."""

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

# Bodies of 24x24 SVGs. They are stroked with the icon color; "currentColor" marks filled parts.
_SHAPES = {
    "open": '<path d="M3 19V5h6l2 3h9v3"/><path d="M3 19l3.5-8H22l-3.5 8z"/>',
    "save": '<path d="M4 4h12l4 4v12H4z"/><path d="M8 4v5h7V4"/><path d="M7 20v-7h10v7"/>',
    "save_as": (
        '<path d="M11 20H3V4h11l4 4v2"/><path d="M7 4v5h6V4"/>'
        '<path d="M13 21l.8-3.2L20 11.6l2.4 2.4-6.2 6.2z"/>'
    ),
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "quit": '<path d="M10 4H4v16h6"/><path d="M9 12h12M17 8l4 4-4 4"/>',
    "undo": '<path d="M8 4L3 9l5 5"/><path d="M3 9h11a6 6 0 0 1 0 12H9"/>',
    "redo": '<path d="M16 4l5 5-5 5"/><path d="M21 9H10a6 6 0 0 0 0 12h5"/>',
    "select": (
        '<path d="M2 12c2.5-4.5 6-6.5 10-6.5s7.5 2 10 6.5c-2.5 4.5-6 6.5-10 6.5'
        'S4.5 16.5 2 12z"/><circle cx="12" cy="12" r="3"/>'
    ),
    "cover": (
        '<path d="M3 5h18M3 19h12"/>'
        '<rect x="3" y="9" width="18" height="6" rx="1" fill="currentColor"/>'
    ),
    "redact": (
        '<path d="M13 3H5v18h14V9z"/><path d="M13 3v6h6"/>'
        '<rect x="8" y="12" width="8" height="4" fill="currentColor"/>'
    ),
    "symbols": (
        '<path d="M13 3H5v18h14V9z"/><path d="M13 3v6h6"/>'
        '<path d="M10.5 11l-1 7M14.5 11l-1 7M8 13.2h8M7.6 16h8"/>'
    ),
    "remove": '<path d="M3 7V4h12v3M9 4v16M6 20h6"/><path d="M15 13l6 6M21 13l-6 6"/>',
    "edit": (
        '<path d="M3 7V4h12v3M9 4v16M6 20h3"/><path d="M13 21l.8-3.2L20 11.6l2.4 2.4-6.2 6.2z"/>'
    ),
    "move": (
        '<path d="M12 2v20M2 12h20"/>'
        '<path d="M9 5l3-3 3 3M9 19l3 3 3-3M5 9l-3 3 3 3M19 9l3 3-3 3"/>'
    ),
    "snap": (
        '<path d="M3 7V3h4M17 3h4v4M21 17v4h-4M7 21H3v-4"/><path d="M8 9V8h8v1M12 8v8M10.5 16h3"/>'
    ),
    "previous": '<path d="M5 4h14"/><path d="M12 21V9M6 14l6-6 6 6"/>',
    "next": '<path d="M5 20h14"/><path d="M12 3v12M6 10l6 6 6-6"/>',
    "insert": '<path d="M3 7V4h12v3M9 4v16M6 20h6"/><path d="M18 13v8M14 17h8"/>',
    "rotate_left": (
        '<path d="M4 4v5h5"/><path d="M4.5 9A8.5 8.5 0 1 1 4 14"/>'
        '<rect x="10" y="10" width="5" height="7"/>'
    ),
    "rotate_right": (
        '<path d="M20 4v5h-5"/><path d="M19.5 9A8.5 8.5 0 1 0 20 14"/>'
        '<rect x="9" y="10" width="5" height="7"/>'
    ),
    "delete_pages": '<path d="M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14"/><path d="M10 11v6M14 11v6"/>',
    "page_up": '<path d="M12 15V3M7 8l5-5 5 5"/><rect x="5" y="17" width="14" height="4"/>',
    "page_down": '<path d="M12 9v12M7 16l5 5 5-5"/><rect x="5" y="3" width="14" height="4"/>',
    "insert_pdf": ('<path d="M13 3H5v18h14V9z"/><path d="M13 3v6h6"/><path d="M12 12v6M9 15h6"/>'),
    "search": (
        '<path d="M3 5h9M3 10h5M3 15h5M3 20h9"/><circle cx="15" cy="12" r="4.5"/>'
        '<path d="M18.5 15.5L22 19"/>'
    ),
    "find_previous": '<path d="M5 15l7-7 7 7"/>',
    "find_next": '<path d="M5 9l7 7 7-7"/>',
    "zoom_in": '<circle cx="10" cy="10" r="7"/><path d="M15 15l6 6M10 7v6M7 10h6"/>',
    "zoom_out": '<circle cx="10" cy="10" r="7"/><path d="M15 15l6 6M7 10h6"/>',
    "zoom_reset": '<path d="M4 8l3-2v12M16 8l3-2v12"/><path d="M12 9.5v.1M12 15v.1"/>',
    "zoom_fit": '<path d="M3 4v16M21 4v16"/><path d="M6 12h12M9 9l-3 3 3 3M15 9l3 3-3 3"/>',
    "fullscreen": '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/>',
    "more": '<path d="M6 6l6 6-6 6M13 6l6 6-6 6"/>',
    "dark": '<path d="M20 14.5A8.5 8.5 0 1 1 9.5 4a7 7 0 0 0 10.5 10.5z"/>',
}
_SIZES = (16, 20, 24, 32, 40, 48, 64, 96)


def _icon(body: str, color: str, disabled_color: str) -> QIcon:
    icon = QIcon()
    for mode, stroke in (
        (QIcon.Mode.Normal, color),
        (QIcon.Mode.Active, color),
        (QIcon.Mode.Selected, color),
        (QIcon.Mode.Disabled, disabled_color),
    ):
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
            f'stroke="{stroke}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
            f"{body.replace('currentColor', stroke)}</svg>"
        )
        renderer = QSvgRenderer(QByteArray(svg.encode()))
        for size in _SIZES:
            pixmap = QPixmap(size, size)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            renderer.render(painter)
            painter.end()
            icon.addPixmap(pixmap, mode)
    return icon


def line_icon(name: str, color: str, disabled_color: str) -> QIcon:
    return _icon(_SHAPES[name], color, disabled_color)


def swatch_icon(fill: QColor, border: str, disabled_color: str) -> QIcon:
    """A color sample. The border keeps it visible when it matches the background."""
    body = f'<rect x="3" y="3" width="18" height="18" rx="4" fill="{fill.name()}"/>'
    return _icon(body, border, disabled_color)
