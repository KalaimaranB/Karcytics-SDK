"""The "▶ N min" marks of a station's videos, on the path just before it.

A station's videos stack on its incoming line, left of it, one mark each. A watched video's mark
shows a tick and steps back. The marks are optional extras: they never pulse and they are never
fogged shut, so a video can be watched before its station opens.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen

from ...academy.roadmaps import Roadmap
from ...academy.videos import Video
from ..plugin_theme import Colors, Fonts
from .colours import with_alpha
from .layout import MapLayout
from .style import make_font

if TYPE_CHECKING:
    from .paint import MapPainter

MARK_W = 62.0
MARK_H = 20.0
MARK_GAP = 5.0
MARK_CLEAR = 10.0  # between the marks and the station


@dataclass(frozen=True)
class VideoMark:
    """Where one video's mark is, in map units."""

    node_id: str
    video: Video
    rect: QRectF


def video_marks(roadmap: Roadmap, layout: MapLayout) -> list[VideoMark]:
    """Every video's mark: stacked left of its station, centred on the line into it."""
    out: list[VideoMark] = []
    for node in roadmap.nodes():
        centre = layout.points.get(node.id)
        if centre is None or not node.videos:
            continue
        right = centre.x() - layout.radius(node.id, roadmap) - MARK_CLEAR
        total = len(node.videos) * MARK_H + (len(node.videos) - 1) * MARK_GAP
        top = centre.y() - total / 2
        for i, video in enumerate(node.videos):
            rect = QRectF(right - MARK_W, top + i * (MARK_H + MARK_GAP), MARK_W, MARK_H)
            out.append(VideoMark(node.id, video, rect))
    return out


def mark_at(marks: list[VideoMark], point: QPointF) -> VideoMark | None:
    """The mark under a map point, if any."""
    return next((m for m in marks if m.rect.adjusted(-3, -3, 3, 3).contains(point)), None)


class MarkSet:
    """A map's video marks: where they are, which is under the pointer, which were watched."""

    def __init__(self) -> None:
        self.marks: list[VideoMark] = []
        self.watched: frozenset[str] = frozenset()  # video ids
        self.hovered = ""  # the video id under the pointer

    def place(self, roadmap: Roadmap, layout: MapLayout) -> None:
        """Put the marks where a new layout wants them."""
        self.marks = video_marks(roadmap, layout)
        self.hovered = ""

    def at(self, point: QPointF) -> VideoMark | None:
        """The mark under a map point, if any."""
        return mark_at(self.marks, point)

    def hover(self, mark: VideoMark | None) -> bool:
        """Note the mark under the pointer; whether that changed."""
        wanted = mark.video.id if mark is not None else ""
        changed, self.hovered = wanted != self.hovered, wanted
        return changed


def mark_text(video: Video, watched: bool) -> str:
    """What a mark says."""
    length = f"{video.minutes} min" if video.minutes else "video"
    return f"{'✓' if watched else '▶'} {length}"


def draw_video_marks(view: MapPainter, painter: QPainter) -> None:
    """Draw every video's mark for the painter's roadmap."""
    accent = QColor(Colors.ACCENT_PRIMARY)
    font = make_font(Fonts.FAMILY_UI, view.pt(Fonts.SIZE_SMALL - 1, 8), bold=True)
    painter.save()
    painter.setFont(font)
    for mark in video_marks(view.roadmap, view.layout):
        watched = mark.video.id in view.watched
        hovered = mark.video.id == view.hovered_video
        painter.setPen(QPen(with_alpha(accent, 0.45 if watched and not hovered else 0.95), 1.4))
        painter.setBrush(with_alpha(accent, 0.28 if hovered else 0.12) if not watched else QColor(Colors.BG_DARKEST))
        painter.drawRoundedRect(mark.rect, MARK_H / 2, MARK_H / 2)
        ink = QColor(Colors.FG_SECONDARY) if watched and not hovered else QColor(Colors.FG_PRIMARY)
        painter.setPen(ink)
        painter.drawText(mark.rect, Qt.AlignmentFlag.AlignCenter, mark_text(mark.video, watched))
    painter.restore()
