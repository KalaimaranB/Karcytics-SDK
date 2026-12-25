"""Small pieces shared by the Roadmaps page's panels: state names, durations and plain labels."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QWidget

from .glyphs import pixmap

STATE_TEXT = {
    "done": "Done",
    "in_progress": "In progress",
    "available": "Ready to start",
    "locked": "Locked",
    "planned": "Coming soon",
}
STAGE_TEXT = {"locked": "Locked", "open": "Open", "complete": "Complete"}
KIND_TEXT = {"course": "COURSE", "challenge": "CHALLENGE"}


def indent(width: int) -> QWidget:
    """An empty, fixed-width space."""
    spacer = QWidget()
    spacer.setFixedWidth(width)
    spacer.setStyleSheet("background: transparent;")
    return spacer


def hours(minutes: int) -> str:
    """A duration for people: minutes, or about so many hours."""
    if minutes < 90:
        return f"{minutes} min"
    return f"about {round(minutes / 60)} h"


def icon_label(svg: str, size: int, colour: str) -> QLabel:
    """A label showing ``svg`` in ``colour``."""
    label = QLabel()
    label.setPixmap(pixmap(svg, size, colour))
    label.setFixedSize(size, size)
    label.setStyleSheet("background: transparent; border: none;")
    return label


def plain_label(text: str = "", *, wrap: bool = True) -> QLabel:
    """A plain-text label: roadmap text comes from a module, so it is never read as rich text."""
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    return label
