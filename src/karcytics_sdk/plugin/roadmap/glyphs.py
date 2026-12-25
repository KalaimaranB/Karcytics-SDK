"""The Hub's own small icons for the Academy roadmaps: locks, ticks, medals and legend shapes.

Drawn in the same 24×24 line style as the modules' station icons and tinted the same way
(``icons.stencil``), so the roadmap uses no emoji. ``pixmap`` and ``qicon`` turn one into a
widget image in the current theme's colours.
"""

from __future__ import annotations

from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPixmap

from .icons import stencil

_HEAD = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#000" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
)


def _svg(body: str) -> str:
    return f"{_HEAD}{body}</svg>"


LOCK = _svg('<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7.5a4 4 0 0 1 8 0V11"/>')
CHECK = _svg('<path d="m4.5 12.5 5 5 10-11" stroke-width="2.6"/>')
MEDAL = _svg(
    '<path d="m8 2 4 6 4-6"/><circle cx="12" cy="15" r="6"/>'
    '<path d="m12 12 1 2.1 2.3.3-1.7 1.6.4 2.3-2-1.1-2 1.1.4-2.3-1.7-1.6 2.3-.3z" '
    'fill="#000" stroke-width="1"/>'
)
CUP = _svg(  # the roadmap trophy
    '<path d="M7 4h10v5a5 5 0 0 1-10 0z"/><path d="M7 6H4v1.5A3.5 3.5 0 0 0 7.5 11"/>'
    '<path d="M17 6h3v1.5a3.5 3.5 0 0 1-3.5 3.5"/><path d="M12 14v3M8 21h8M9.5 17h5l.5 4h-6z"/>'
)
MAP = _svg('<path d="m3 6 6-3 6 3 6-3v15l-6 3-6-3-6 3z"/><path d="M9 3v15M15 6v15"/>')
BOOK = _svg(
    '<path d="M4 4.5A1.5 1.5 0 0 1 5.5 3H20v15H5.5A1.5 1.5 0 0 0 4 19.5z"/>'
    '<path d="M4 19.5A1.5 1.5 0 0 0 5.5 21H20v-3"/><path d="M8 7h8"/>'
)
COURSE = _svg('<circle cx="12" cy="12" r="7" fill="#000"/>')
CHALLENGE = _svg('<rect x="7" y="7" width="10" height="10" rx="1.5" fill="#000" transform="rotate(45 12 12)"/>')
READY = _svg('<circle cx="12" cy="12" r="7.5"/><circle cx="12" cy="12" r="3.5" fill="#000"/>')
PLANNED = _svg('<circle cx="12" cy="12" r="7.5" stroke-dasharray="3 3"/>')
OPEN = _svg('<circle cx="12" cy="12" r="7"/>')


def pixmap(svg: str, size: int, colour: QColor | str) -> QPixmap:
    """``svg`` as a ``size``×``size`` (logical) pixmap in ``colour``, sharp on this screen."""
    screen = QGuiApplication.primaryScreen()
    ratio = screen.devicePixelRatio() if screen is not None else 1.0
    image = stencil(svg, max(1, round(size * ratio)), QColor(colour).rgba())
    if image is None:
        return QPixmap()
    out = QPixmap.fromImage(image)
    out.setDevicePixelRatio(ratio)
    return out


def qicon(svg: str, size: int, colour: QColor | str) -> tuple[QIcon, QSize]:
    """``svg`` as a button icon in ``colour``, and the size to show it at."""
    return QIcon(pixmap(svg, size, colour)), QSize(size, size)
