"""The moment a badge is earned: a medal pops up over the roadmap with rays and confetti.

When the learner comes back to a roadmap having completed a stage since they last looked, the
page plays one award for each new badge (and one for the trophy when the whole roadmap is done).
Each award shows the stage's own icon on a medal in the stage's colour, its art behind the icon,
the badge's name and what it took. A click, a key or a few seconds moves on to the next; when the
last one closes, ``finished`` fires so the map can play its smaller bursts.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFontMetricsF,
    QHideEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPolygonF,
    QRadialGradient,
    QShowEvent,
)
from PySide6.QtWidgets import QWidget

from ...academy.installed import BADGE_PREFIX, TROPHY_MILESTONE, InstalledRoadmap
from ..plugin_theme import Colors, Fonts
from .colours import with_alpha
from .glyphs import CUP, MEDAL
from .medal import paint_medal
from .style import make_font, stage_colour

TICK_MS = 16
SHOW_S = 4.6  # an award moves on by itself after this long
MIN_S = 0.6  # clicks before this are ignored, so a stray click doesn't skip the moment
FADE_S = 0.35
POP_S = 0.7
CONFETTI = 120
GRAVITY = 420.0  # px/s², for the confetti


@dataclass(frozen=True)
class Award:
    """One thing to celebrate: a stage's badge, or the roadmap's trophy."""

    title: str  # the badge's name, e.g. "Spectral Specialist"
    kicker: str  # the small line above, e.g. "BADGE EARNED"
    detail: str  # what it took, e.g. "Spectral complete · 7 stations"
    colour: QColor
    icon: str = ""  # SVG: the stage's icon, or the roadmap's
    art: str = ""  # SVG: the stage's art, faint behind the icon
    trophy: bool = False


@dataclass
class _Piece:
    x: float
    y: float
    vx: float
    vy: float
    spin: float
    angle: float
    size: float
    colour: QColor


def awards_for(entry: InstalledRoadmap, news: list[str]) -> list[Award]:
    """The awards for the new milestones: one per badge earned, then the trophy."""
    roadmap = entry.roadmap
    awards = []
    for key in news:
        if key.startswith(BADGE_PREFIX):
            stage = roadmap.stage(key.removeprefix(BADGE_PREFIX))
            if stage is None:
                continue
            fundamentals = stage.kind == "trunk"
            title = stage.badge or ("The tracks are open" if fundamentals else stage.title)
            awards.append(
                Award(
                    title=title,
                    kicker="FUNDAMENTALS COMPLETE" if fundamentals else "BADGE EARNED",
                    detail=f"{stage.title}  ·  {len(stage.nodes)} stations complete",
                    colour=stage_colour(roadmap, stage.id),
                    icon=stage.icon,
                    art=stage.art,
                )
            )
        elif key == TROPHY_MILESTONE:
            awards.append(
                Award(
                    title=roadmap.badge or roadmap.title,
                    kicker="ROADMAP COMPLETE",
                    detail=f"{roadmap.title}  ·  every track done",
                    colour=QColor(Colors.ACCENT_WARNING),
                    icon=roadmap.icon,
                    trophy=True,
                )
            )
    return awards


def _ease_out_back(t: float) -> float:
    """0 → 1 with a little overshoot: the medal pops."""
    t = min(max(t, 0.0), 1.0) - 1
    return 1 + 2.7 * t**3 + 1.7 * t**2


class BadgeCeremony(QWidget):
    """An overlay over its parent that plays awards one after another."""

    finished = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("academy_badge_ceremony")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._queue: list[Award] = []
        self._t = 0.0
        self._pieces: list[_Piece] = []
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)
        parent.installEventFilter(self)
        self.hide()

    # Public ------------------------------------------------------------------

    def play(self, awards: list[Award]) -> None:
        """Play ``awards`` in turn (after any still queued)."""
        if not awards:
            return
        starting = not self._queue
        self._queue += awards
        if (parent := self.parentWidget()) is not None:
            self.setGeometry(parent.rect())
        if starting:
            self._start()
        self.show()
        self.raise_()
        self.setFocus()

    @property
    def current(self) -> Award | None:
        """The award showing, or None."""
        return self._queue[0] if self._queue else None

    @property
    def remaining(self) -> int:
        """How many awards are left, counting the one showing."""
        return len(self._queue)

    def advance(self) -> None:
        """Move on to the next award, or close after the last."""
        if self._queue:
            self._queue.pop(0)
        if self._queue:
            self._start()
            self.update()
            return
        self.hide()
        self.finished.emit()

    # Qt ----------------------------------------------------------------------

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Cover the parent as it resizes."""
        parent = self.parentWidget()
        if parent is not None and watched is parent and event.type() == QEvent.Type.Resize:
            self.setGeometry(parent.rect())
        return super().eventFilter(watched, event)

    def showEvent(self, event: QShowEvent) -> None:
        """The clock runs only while the award can be seen."""
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event: QHideEvent) -> None:
        """Stop the clock off screen."""
        self._timer.stop()
        super().hideEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """A click moves on (after a moment), and never reaches the map underneath."""
        if self._t >= MIN_S:
            self.advance()
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Escape, Enter or Space move on."""
        keys = (Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space)
        if event.key() in keys and self._t >= MIN_S:
            self.advance()
        event.accept()

    def paintEvent(self, event: QPaintEvent) -> None:
        """Scrim, rays, medal, confetti and words."""
        award = self.current
        if award is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        fade = self._fade()
        painter.setOpacity(fade)
        rect = QRectF(self.rect())
        painter.fillRect(rect, with_alpha(QColor(Colors.BG_DARKEST), 0.84))
        r = min(rect.width(), rect.height()) * (0.15 if award.trophy else 0.12)
        r = max(56.0, min(r, 110.0))
        centre = QPointF(rect.center().x(), rect.center().y() - r * 0.45)
        self._rays(painter, centre, r, award.colour)
        pop = _ease_out_back(self._t / POP_S)
        if pop > 0.01:
            painter.save()
            painter.translate(centre)
            painter.scale(pop, pop)
            self._medal(painter, r, award)
            painter.restore()
        self._confetti(painter)
        self._words(painter, rect, centre, r, award)
        painter.end()

    # Animation ---------------------------------------------------------------

    def _start(self) -> None:
        self._t = 0.0
        award = self._queue[0]
        seed = sum(map(ord, award.title)) or 1
        rng = random.Random(seed)
        palette = [
            award.colour,
            award.colour.lighter(150),
            QColor(Colors.ACCENT_WARNING),
            QColor(Colors.FG_PRIMARY),
        ]
        rect = QRectF(self.rect()) if self.width() > 0 else QRectF(0, 0, 800, 600)
        origin = QPointF(rect.center().x(), rect.center().y() - 40)
        self._pieces = []
        for _ in range(CONFETTI):
            angle = rng.uniform(-math.pi, 0)  # upwards, fanning out
            speed = rng.uniform(180, 520)
            self._pieces.append(
                _Piece(
                    origin.x(),
                    origin.y(),
                    math.cos(angle) * speed,
                    math.sin(angle) * speed,
                    rng.uniform(-9, 9),
                    rng.uniform(0, math.tau),
                    rng.uniform(4, 9),
                    rng.choice(palette),
                )
            )

    def _tick(self) -> None:
        dt = TICK_MS / 1000
        self._t += dt
        for p in self._pieces:
            p.vy += GRAVITY * dt
            p.vx *= 0.99
            p.x += p.vx * dt
            p.y += p.vy * dt
            p.angle += p.spin * dt
        if self._t >= SHOW_S:
            self.advance()
        else:
            self.update()

    def _fade(self) -> float:
        rise = min(1.0, self._t / FADE_S)
        fall = min(1.0, max(0.0, (SHOW_S - self._t) / FADE_S))
        return min(rise, fall)

    # Drawing -----------------------------------------------------------------

    def _rays(self, painter: QPainter, centre: QPointF, r: float, colour: QColor) -> None:
        glow = QRadialGradient(centre, r * 3.2)
        glow.setColorAt(0.0, with_alpha(colour, 0.34))
        glow.setColorAt(1.0, with_alpha(colour, 0.0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(centre, r * 3.2, r * 3.2)
        turn = self._t * 12  # degrees per second
        reach = r * 3.0
        painter.setBrush(with_alpha(colour, 0.10))
        for i in range(14):
            a = math.radians(turn + i * 360 / 14)
            half = math.radians(5)
            painter.drawPolygon(
                QPolygonF(
                    [
                        centre,
                        centre + QPointF(math.cos(a - half), math.sin(a - half)) * reach,
                        centre + QPointF(math.cos(a + half), math.sin(a + half)) * reach,
                    ]
                )
            )

    def _medal(self, painter: QPainter, r: float, award: Award) -> None:
        """The medal at the origin, with a shine sweeping across it once, just after the pop."""
        icon = award.icon or (CUP if award.trophy else MEDAL)
        disc = paint_medal(painter, r, award.colour, icon, award.art)
        inner = r * 0.84
        sweep = (self._t - POP_S * 0.6) / 0.8
        if 0 < sweep < 1:
            painter.save()
            painter.setClipPath(disc)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(with_alpha(QColor("#ffffff"), 0.16 * math.sin(math.pi * sweep)))
            x = -inner * 1.6 + sweep * inner * 3.2
            painter.drawPolygon(
                QPolygonF(
                    [
                        QPointF(x - inner * 0.25, -inner),
                        QPointF(x + inner * 0.15, -inner),
                        QPointF(x + inner * 0.45, inner),
                        QPointF(x + inner * 0.05, inner),
                    ]
                )
            )
            painter.restore()

    def _confetti(self, painter: QPainter) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        for p in self._pieces:
            painter.save()
            painter.translate(p.x, p.y)
            painter.rotate(math.degrees(p.angle))
            painter.setBrush(p.colour)
            painter.drawRect(QRectF(-p.size / 2, -p.size / 4, p.size, p.size / 2))
            painter.restore()

    def _words(self, painter: QPainter, rect: QRectF, centre: QPointF, r: float, award: Award) -> None:
        rise = _ease_out_back((self._t - 0.25) / POP_S)
        if rise <= 0:
            return
        kicker_font = make_font(Fonts.FAMILY_UI, Fonts.SIZE_NORMAL, bold=True)
        kicker_font.setLetterSpacing(kicker_font.SpacingType.AbsoluteSpacing, 3)
        title_font = make_font(Fonts.FAMILY_HEADINGS, Fonts.SIZE_XLARGE + 8, bold=True)
        detail_font = make_font(Fonts.FAMILY_UI, Fonts.SIZE_NORMAL + 1)
        hint_font = make_font(Fonts.FAMILY_UI, Fonts.SIZE_SMALL)
        shift = (1 - min(rise, 1.0)) * 18
        top = centre.y() + r * 1.75 + shift
        width = rect.width() - 80
        lines = [
            (kicker_font, award.kicker, award.colour.lighter(130)),
            (title_font, award.title, QColor(Colors.FG_PRIMARY)),
            (detail_font, award.detail, QColor(Colors.FG_SECONDARY)),
        ]
        painter.save()
        painter.setOpacity(painter.opacity() * min(rise, 1.0))
        for font, text, ink in lines:
            if not text:
                continue
            metrics = QFontMetricsF(font)
            painter.setFont(font)
            painter.setPen(ink)
            shown = metrics.elidedText(text, Qt.TextElideMode.ElideRight, width)
            painter.drawText(QRectF(40, top, width, metrics.height()), Qt.AlignmentFlag.AlignHCenter, shown)
            top += metrics.height() + 6
        painter.restore()
        left = len(self._queue) - 1
        hint = "Click to continue" + (f"  ·  {left} more" if left else "")
        painter.setFont(hint_font)
        painter.setPen(with_alpha(QColor(Colors.FG_SECONDARY), 0.8))
        painter.drawText(QRectF(0, rect.bottom() - 44, rect.width(), 24), Qt.AlignmentFlag.AlignHCenter, hint)
