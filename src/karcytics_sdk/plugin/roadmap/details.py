"""The longer story of a roadmap, stage, course or challenge, drawn in the Roadmaps side panel.

A module gives each item ``details`` (``karcytics_sdk.academy.details``): sections of a known kind
(the investigation question, goal, theory, software skills, data, story or a note), each a
paragraph and/or a list of points. This draws them in the module's order. A ``question`` is a
callout in the stage's colour, since it is what the stage or course sets out to answer. Every other
kind is a small heading over its text. Everything is plain text: it comes from a module.

New kinds need nothing here beyond, at most, an entry in ``_CALLOUT_KINDS``: the SDK gives every
kind its heading, and reads a kind it doesn't know as a note.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ...academy.details import Detail
from ..plugin_theme import Colors, Fonts, theme_manager
from .widgets import plain_label

if TYPE_CHECKING:
    from .detail import RoadmapDetail

_CALLOUT_KINDS = frozenset({"question"})


def add_details(panel: RoadmapDetail, details: Sequence[Detail], colour: str) -> None:
    """Add ``details`` to the panel, after a divider; nothing when there are none."""
    if not details:
        return
    panel.add_divider()
    for detail in details:
        if detail.kind in _CALLOUT_KINDS:
            panel.add_widget(_callout(detail, colour))
        else:
            panel.add_widget(_section(detail))


def _callout(detail: Detail, colour: str) -> QFrame:
    """A question: its heading and words in a box edged in the stage's colour."""
    box = QFrame()
    box.setObjectName("academy_detail_callout")
    theme_manager.apply_style(
        box,
        f"""
        QFrame#academy_detail_callout {{
            background: {Colors.BG_MEDIUM};
            border: none;
            border-left: 3px solid {colour};
            border-radius: 6px;
        }}
        """,
    )
    layout = QVBoxLayout(box)
    layout.setContentsMargins(12, 9, 10, 10)
    layout.setSpacing(4)
    layout.addWidget(_label(detail.heading.upper(), Fonts.CAPTION, colour))
    font = Fonts.BODY
    font.setBold(True)
    if detail.text:
        layout.addWidget(_label(detail.text, font, Colors.FG_PRIMARY))
    for item in detail.items:
        layout.addWidget(_point(item, font, Colors.FG_PRIMARY))
    return box


def _section(detail: Detail) -> QWidget:
    """A heading in small capitals, then the paragraph, then the points."""
    section = QWidget()
    section.setObjectName("academy_detail_section")
    theme_manager.apply_style(section, "background: transparent; border: none;")
    layout = QVBoxLayout(section)
    layout.setContentsMargins(0, 4, 0, 0)
    layout.setSpacing(4)
    layout.addWidget(_label(detail.heading.upper(), Fonts.CAPTION, Colors.FG_SECONDARY))
    if detail.text:
        layout.addWidget(_label(detail.text, Fonts.BODY, Colors.FG_PRIMARY))
    for item in detail.items:
        layout.addWidget(_point(item, Fonts.BODY, Colors.FG_PRIMARY))
    return section


def _point(text: str, font: QFont, colour: str) -> QWidget:
    """One point of a list: a bullet, and the words wrapping beside it."""
    row = QWidget()
    theme_manager.apply_style(row, "background: transparent; border: none;")
    layout = QHBoxLayout(row)
    layout.setContentsMargins(2, 0, 0, 0)
    layout.setSpacing(7)
    layout.addWidget(_label("•", font, Colors.FG_SECONDARY, wrap=False), 0, Qt.AlignmentFlag.AlignTop)
    layout.addWidget(_label(text, font, colour), 1)
    return row


def _label(text: str, font: QFont, colour: str, *, wrap: bool = True) -> QLabel:
    label = plain_label(text, wrap=wrap)
    label.setFont(font)
    theme_manager.apply_style(label, f"color: {colour}; background: transparent; border: none;")
    return label
