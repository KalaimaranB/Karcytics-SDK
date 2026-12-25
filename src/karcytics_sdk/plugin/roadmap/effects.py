"""Effects on the roadmap map: fog over a locked track, and a burst for something newly done.

A locked track is drawn, then veiled: its art shows faintly through the fog, with a medallion that
says what it is, what opens it and what it earns. The map lifts the fog (``level`` towards 0) while
the pointer is over the track, so a learner can still look inside.

A celebration is a ring and sparks that grow from a station, badge or trophy as ``t`` runs from 0
to 1, for things done since the learner last looked.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPen

from ..plugin_theme import Colors, Fonts
from .colours import mix, with_alpha
from .glyphs import CUP, LOCK, MEDAL
from .icons import draw_art, draw_icon
from .layout import BADGE_R, TROPHY, TROPHY_R, Lane
from .style import make_font, stage_colour, wrap

if TYPE_CHECKING:
    from .paint import MapPainter

FOG = 0.88  # how much of a locked track the fog hides


def draw_fog(mp: MapPainter, painter: QPainter, lane: Lane, level: float) -> None:
    """Veil a locked track; ``level`` 1 is fully fogged, 0 is clear."""
    if level <= 0.01:
        return
    stage = lane.stage
    colour = stage_colour(mp.roadmap, stage.id)
    path = QPainterPath()
    path.addRoundedRect(lane.rect, 16, 16)
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(with_alpha(QColor(Colors.BG_DARKEST), FOG * level))
    painter.drawPath(path)
    painter.setClipPath(path)
    draw_art(painter, stage.art, lane.rect, with_alpha(colour, 0.12 * level))
    painter.setClipping(False)
    medallion = max(0.0, 2 * level - 1)  # gone by half-lifted, before the stations show through
    if medallion > 0:
        painter.setOpacity(medallion)
        _medallion(mp, painter, lane, colour)
    painter.restore()


def _medallion(mp: MapPainter, painter: QPainter, lane: Lane, colour: QColor) -> None:
    stage = lane.stage
    r = max(28.0, 17 / mp.zoom)
    title_font = make_font(Fonts.FAMILY_HEADINGS, mp.pt(Fonts.SIZE_NORMAL + 1, 12), bold=True)
    note_font = make_font(Fonts.FAMILY_UI, mp.pt(Fonts.SIZE_SMALL, 9))
    width = lane.rect.width() - 24
    lines = [(title_font, stage.title, colour)]
    secondary = QColor(Colors.FG_SECONDARY)
    lines.append((note_font, "Unlocks " + mp.needs_text(stage), secondary))
    done = sum(1 for n in stage.nodes if mp.status.nodes.get(n.id) == "done")
    facts = [f"{len(stage.nodes)} steps"] + ([f"{done} done already"] if done else [])
    lines.append((note_font, "  ·  ".join(facts), secondary))
    if stage.badge:
        lines.append((note_font, f"Earns {stage.badge}", colour))
    wrapped = [
        (font, text, ink, QFontMetricsF(font))
        for font, raw, ink in lines
        for text in wrap(raw, QFontMetricsF(font), width, 1)
    ]
    block = 2 * r + 10 + sum(m.lineSpacing() for *_, m in wrapped)
    centre = QPointF(lane.rect.center().x(), lane.rect.center().y() - block / 2 + r)

    painter.setPen(QPen(with_alpha(colour, 0.75), 2.5))
    painter.setBrush(mix(QColor(Colors.BG_DARKEST), colour, 0.16))
    painter.drawEllipse(centre, r, r)
    side = r * 1.05
    draw_icon(
        painter,
        stage.icon or MEDAL,
        QRectF(centre.x() - side / 2, centre.y() - side / 2, side, side),
        colour,
    )
    lock = QPointF(centre.x() + r * 0.72, centre.y() + r * 0.72)
    lr = r * 0.38
    painter.setPen(QPen(QColor(Colors.BG_DARKEST), 2))
    painter.setBrush(QColor(Colors.FG_SECONDARY))
    painter.drawEllipse(lock, lr, lr)
    mark = QRectF(lock.x() - lr * 0.6, lock.y() - lr * 0.6, lr * 1.2, lr * 1.2)
    draw_icon(painter, LOCK, mark, QColor(Colors.BG_DARKEST))

    y = centre.y() + r + 10
    for font, text, ink, metrics in wrapped:
        painter.setFont(font)
        painter.setPen(ink)
        box = QRectF(lane.rect.left() + 12, y, width, metrics.lineSpacing())
        painter.drawText(box, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, text)
        y += metrics.lineSpacing()


def celebration_point(mp: MapPainter, key: str) -> tuple[QPointF, float, QColor] | None:
    """Where a celebration for ``key`` (a node id, ``badge:<stage>`` or the trophy) happens."""
    if key == TROPHY:
        p = mp.layout.points.get(TROPHY)
        return (p, TROPHY_R, QColor(Colors.ACCENT_WARNING)) if p is not None else None
    if key.startswith("badge:"):
        lane = mp.layout.lanes.get(key.split(":", 1)[1])
        if lane is None or lane.badge is None:
            return None
        return lane.badge, BADGE_R, stage_colour(mp.roadmap, lane.stage.id)
    p = mp.layout.points.get(key)
    stage = mp.roadmap.stage_of(key)
    if p is None or stage is None:
        return None
    return p, mp.layout.radius(key, mp.roadmap), stage_colour(mp.roadmap, stage.id)


def draw_celebration(mp: MapPainter, painter: QPainter, key: str, t: float) -> None:
    """A ring and sparks growing from ``key`` as ``t`` runs 0 → 1."""
    found = celebration_point(mp, key)
    if found is None or not 0 <= t <= 1:
        return
    p, r, colour = found
    ease = 1 - (1 - t) ** 3
    fade = 1 - t
    painter.save()
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for i, spread in enumerate((1.0, 0.6)):
        ring = r + 8 + 64 * ease * spread
        painter.setPen(QPen(with_alpha(colour, 0.9 * fade * (1 - 0.4 * i)), 3.5 - i))
        painter.drawEllipse(p, ring, ring)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(with_alpha(colour, fade))
    for k in range(12):
        angle = math.tau * k / 12 + 0.3
        reach = r + 14 + 78 * ease
        spark = QPointF(p.x() + reach * math.cos(angle), p.y() + reach * math.sin(angle))
        painter.drawEllipse(spark, 3.6 * fade + 0.6, 3.6 * fade + 0.6)
    if key == TROPHY or key.startswith("badge:"):
        glow = 1 + 0.35 * math.sin(math.pi * t)
        side = r * 1.1 * glow
        draw_icon(
            painter,
            CUP if key == TROPHY else MEDAL,
            QRectF(p.x() - side / 2, p.y() - r - 18 - side, side, side),
            with_alpha(colour, fade),
        )
    painter.restore()


def draw_comet(painter: QPainter, path: QPainterPath, colour: QColor, travel: float) -> None:
    """A light running along the line to the next station (``travel`` 0 to 1): go there next."""
    p = path.pointAtPercent(travel)
    fade = math.sin(math.pi * travel)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(with_alpha(colour, 0.25 * fade))
    painter.drawEllipse(p, 11, 11)
    painter.setBrush(with_alpha(colour.lighter(140), fade))
    painter.drawEllipse(p, 4.5, 4.5)
