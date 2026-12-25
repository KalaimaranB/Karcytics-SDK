"""Colours and text on the roadmap map: each stage's colour, and titles that fit under a station."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF

from ...academy.roadmaps import Roadmap
from ..plugin_theme import Colors, Fonts

TITLE_W = 136.0
TITLE_LINES = 3


def stage_colour(roadmap: Roadmap, stage_id: str) -> QColor:
    """A stage's colour in the current theme: the trunk in the accent, tracks from the chart palette."""
    stage = roadmap.stage(stage_id)
    if stage is None or stage.kind == "trunk":
        return QColor(Colors.ACCENT_PRIMARY)
    if stage.kind == "capstone":
        return QColor(Colors.ACCENT_WARNING)
    palette = list(Colors.CHART_COLORS or [Colors.ACCENT_PRIMARY])
    picks = [palette[i] for i in (1, 4, 2, 5, 3, 0) if i < len(palette)] or palette
    tracks = [s.id for s in roadmap.stages if s.kind == "track"]
    return QColor(picks[tracks.index(stage_id) % len(picks)])


def title_rect(centre: QPointF, r: float) -> QRectF:
    """Where a station's title goes, under it."""
    line = QFontMetricsF(QFont(Fonts.FAMILY_UI, Fonts.SIZE_SMALL)).lineSpacing()
    return QRectF(centre.x() - TITLE_W / 2, centre.y() + r + 8, TITLE_W, line * TITLE_LINES + 16)


def wrap(text: str, metrics: QFontMetricsF, width: float, max_lines: int) -> list[str]:
    """``text`` in at most ``max_lines`` lines of ``width``; a line that still doesn't fit is elided."""
    lines: list[str] = []
    current = ""
    for word in text.split():
        trial = f"{current} {word}".strip()
        if metrics.horizontalAdvance(trial) <= width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        lines = [*lines[: max_lines - 1], " ".join(lines[max_lines - 1 :])]
    return [metrics.elidedText(line, Qt.TextElideMode.ElideRight, width) for line in lines]


def make_font(family: str, size: float, bold: bool = False) -> QFont:
    """A font of ``family`` at ``size`` points."""
    font = QFont(family)
    font.setPointSizeF(size)
    font.setBold(bold)
    return font
