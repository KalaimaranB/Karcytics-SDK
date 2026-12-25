"""A badge medal, and the shelf of a roadmap's medals.

``paint_medal`` draws one medal (ribbon tails, a rim in the stage's colour, its art faint on the
disc and its icon on top); the badge ceremony draws it large, and ``BadgeShelf`` draws a row of
small ones in the side panel: earned medals in colour, the rest greyed until they are won.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QHelpEvent, QPainter, QPainterPath, QPaintEvent, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from ...academy.installed import InstalledRoadmap
from ..plugin_theme import Colors
from .colours import mix, with_alpha
from .glyphs import CUP, MEDAL
from .icons import draw_art, draw_icon
from .style import stage_colour

SHELF_R = 17.0  # a shelf medal's radius
SHELF_STEP = 50  # px from one shelf medal to the next
SHELF_ROW = 62  # px per row of medals


def paint_medal(painter: QPainter, r: float, colour: QColor, icon: str, art: str = "") -> QPainterPath:
    """A medal of radius ``r`` centred on the origin. Returns the disc, to clip a shine to."""
    dark = mix(QColor(Colors.BG_DARKEST), colour, 0.22)
    painter.setPen(Qt.PenStyle.NoPen)
    for tail in (-1, 1):  # ribbon tails behind the disc
        painter.setBrush(colour.darker(130) if tail < 0 else colour.darker(115))
        x = tail * r * 0.42
        painter.drawPolygon(
            QPolygonF(
                [
                    QPointF(x - r * 0.26, r * 0.4),
                    QPointF(x + r * 0.26, r * 0.4),
                    QPointF(x + r * 0.26, r * 1.55),
                    QPointF(x, r * 1.32),
                    QPointF(x - r * 0.26, r * 1.55),
                ]
            )
        )
    painter.setBrush(colour)
    painter.drawEllipse(QPointF(0, 0), r, r)
    inner = r * 0.84
    painter.setBrush(dark)
    painter.drawEllipse(QPointF(0, 0), inner, inner)
    disc = QPainterPath()
    disc.addEllipse(QPointF(0, 0), inner, inner)
    if art:
        painter.save()
        painter.setClipPath(disc)
        draw_art(painter, art, QRectF(-inner, -inner, inner * 2, inner * 2), with_alpha(colour, 0.22))
        painter.restore()
    painter.setPen(QPen(with_alpha(colour.lighter(140), 0.7), max(1.0, r * 0.025)))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(QPointF(0, 0), inner * 0.9, inner * 0.9)
    side = inner * 1.05
    draw_icon(painter, icon or MEDAL, QRectF(-side / 2, -side / 2, side, side), colour.lighter(125))
    return disc


@dataclass(frozen=True)
class ShelfMedal:
    """One medal on the shelf."""

    name: str
    colour: QColor
    icon: str
    earned: bool
    art: str = ""


def shelf_medals(entry: InstalledRoadmap) -> list[ShelfMedal]:
    """A roadmap's medals in order: the fundamentals, each badge, then the trophy."""
    roadmap, status = entry.roadmap, entry.status
    medals = [
        ShelfMedal(
            stage.badge or f"{stage.title} complete",
            stage_colour(roadmap, stage.id),
            stage.icon,
            status.stages.get(stage.id) == "complete",
            stage.art,
        )
        for stage in roadmap.stages
        if stage.badge or stage.kind == "trunk"  # finishing the fundamentals earns a medal too
    ]
    if roadmap.badge:
        medals.append(ShelfMedal(roadmap.badge, QColor(Colors.ACCENT_WARNING), roadmap.icon or CUP, status.complete))
    return medals


class BadgeShelf(QWidget):
    """A row (or rows) of small medals; hover one for its name."""

    def __init__(self, medals: list[ShelfMedal], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("academy_badge_shelf")
        self.medals = medals
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)

    def _columns(self) -> int:
        return max(1, int(self.width() // SHELF_STEP)) if self.width() > 0 else 5

    def hasHeightForWidth(self) -> bool:
        """Rows wrap to the width."""
        return True

    def heightForWidth(self, width: int) -> int:
        """As many rows as the medals need at ``width``."""
        columns = max(1, width // SHELF_STEP)
        return SHELF_ROW * max(1, -(-len(self.medals) // columns))

    def sizeHint(self) -> QSize:
        """Five to a row until laid out."""
        return QSize(SHELF_STEP * 5, self.heightForWidth(SHELF_STEP * 5))

    def centre(self, index: int) -> QPointF:
        """Where medal ``index`` sits."""
        columns = self._columns()
        row, column = divmod(index, columns)
        return QPointF(SHELF_STEP * column + SHELF_STEP / 2, SHELF_ROW * row + SHELF_R + 6)

    def medal_at(self, pos: QPointF) -> int:
        """The medal under ``pos``, or -1."""
        for i in range(len(self.medals)):
            c = self.centre(i)
            if abs(pos.x() - c.x()) <= SHELF_R + 4 and -SHELF_R - 4 <= pos.y() - c.y() <= SHELF_R * 1.6:
                return i
        return -1

    def event(self, event: QEvent) -> bool:
        """A medal's tooltip: its name, and whether it is earned."""
        if event.type() == QEvent.Type.ToolTip and isinstance(event, QHelpEvent):
            i = self.medal_at(QPointF(event.pos()))
            if i >= 0:
                medal = self.medals[i]
                QToolTip.showText(
                    event.globalPos(),
                    f"{medal.name} · {'earned' if medal.earned else 'not earned yet'}",
                    self,
                )
            else:
                QToolTip.hideText()
            return True
        return super().event(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        """The medals: earned in colour, the rest grey and faint."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        grey = QColor(Colors.FG_SECONDARY)
        for i, medal in enumerate(self.medals):
            painter.save()
            painter.translate(self.centre(i))
            if medal.earned:
                paint_medal(painter, SHELF_R, medal.colour, medal.icon, medal.art)
            else:
                painter.setOpacity(0.35)
                paint_medal(painter, SHELF_R, grey, medal.icon)
            painter.restore()
        painter.end()
