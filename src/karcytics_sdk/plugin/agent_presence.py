"""Two indicators that show what a module's AI assistant is doing, for anyone watching.

Someone must be able to see an assistant work in their own window — not read about it
afterwards in a log. A module puts both of these in and hands each the same `AgentActivity`:

- `AssistantChip` goes in the top bar, beside the Karcytics Academy button: a sparkle that
  is still while nothing happens, beats while the assistant works, and turns amber when it
  is waiting for an answer. Clicking it emits `clicked`; what that opens is the module's call.
- `AssistantLine` goes in the footer (`BioFooter.add_item`) and names each call as it runs,
  then keeps the result there for a while, so a glance away does not lose it.

The mark is painted here rather than loaded from a file, so it takes the theme's colours and
stays sharp at any size. The beat and the state machine are plain module functions, which
lets them be checked without drawing anything.

Motion stops entirely when `KARCYTICS_REDUCED_MOTION` is set: the mark is then simply lit.
"""

from __future__ import annotations

import math
import os
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QWidget

from .agent import ASKING, FAILED, RUNNING
from .agent_activity import AgentActivity, Doing
from .plugin_theme import Colors, faded, theme_manager

#: The chip's states, in the order a call walks through them.
IDLE = "idle"
READING = "reading"
CHANGING = "changing"
WAITING = "waiting"
FINISHED = "finished"

#: One heartbeat, and how often it is redrawn. 70 ms is smooth enough for a 15 px mark.
BEAT_MS = 1200
TICK_MS = 70
#: A slow breath, for the wait that needs an answer.
BREATHE_MS = 2000
#: How long a finished call stays on the chip before it goes quiet again.
SETTLE_MS = 2000
#: How long the footer keeps the result of a finished call.
LINGER_MS = 20_000

_FIRST_BEAT = 0.12
_SECOND_FROM = 0.18
_SECOND_TO = 0.28
_SECOND_STRENGTH = 0.55
#: How much bigger the mark gets at the top of a beat.
_GROWTH = 0.16

#: The mark's two stars inside its box: the large one, then the small one at the lower right.
_LARGE = (0.0, 0.72)
_SMALL = (0.60, 1.0)

_ICON = 15
_GAP = 6
_PAD = 10
_MIN_HEIGHT = 28
_RADIUS = 6
_RESTING_ALPHA = 190
_WASH_ALPHA = 26
_MOVING = (READING, CHANGING, WAITING, FINISHED)
_TRUTHY = {"1", "true", "yes"}


def motion_allowed() -> bool:
    """False when this machine has been told to hold still (`KARCYTICS_REDUCED_MOTION`)."""
    return os.environ.get("KARCYTICS_REDUCED_MOTION", "").strip().lower() not in _TRUTHY


def beat_strength(fraction: float) -> float:
    """How hard the mark beats this far (0 to 1) through one heartbeat.

    A heart gives a strong beat, a lighter one just after it, then rests, which is what makes
    this read as alive rather than as a spinner.
    """
    through = fraction % 1.0
    if through < _FIRST_BEAT:
        return math.sin(math.pi * through / _FIRST_BEAT)
    if _SECOND_FROM <= through < _SECOND_TO:
        return _SECOND_STRENGTH * math.sin(math.pi * (through - _SECOND_FROM) / (_SECOND_TO - _SECOND_FROM))
    return 0.0


def breathe_strength(fraction: float) -> float:
    """How lit the mark is this far through one slow breath: in, out, never fully dark."""
    return (1.0 - math.cos(2.0 * math.pi * (fraction % 1.0))) / 2.0


def presence_state(doing: Doing | None) -> str:
    """The state one step of a call puts an indicator in."""
    if doing is None:
        return IDLE
    if doing.phase == ASKING:
        return WAITING
    if doing.phase == RUNNING:
        return CHANGING if doing.changes else READING
    return FINISHED


def presence_text(state: str, doing: Doing | None, changes: int = 0) -> str:
    """What the chip says in `state`: the action, what needs an answer, or what changed."""
    if state == WAITING:
        return "Needs you"
    if state in (READING, CHANGING) and doing is not None:
        return doing.title
    if state == FINISHED:
        return f"{changes} change{'' if changes == 1 else 's'}" if changes else "Done"
    return "Assistant"


def presence_tone(state: str) -> str:
    """The theme colour `state` is drawn in."""
    if state == CHANGING:
        return str(Colors.ACCENT_PRIMARY)
    if state == WAITING:
        return str(Colors.ACCENT_WARNING)
    if state in (READING, FINISHED):
        return str(Colors.FG_PRIMARY)
    return str(Colors.FG_SECONDARY)


def presence_sentence(doing: Doing | None) -> str:
    """One sentence saying what is happening, for the chip's tooltip."""
    if doing is None:
        return "The AI assistant is not doing anything right now."
    if doing.phase == ASKING:
        return doing.note or f"The assistant is waiting for you to allow {doing.title}."
    if doing.phase == RUNNING:
        what = "is changing the analysis" if doing.changes else "is reading the analysis"
        return f"The assistant {what}: {doing.title}."
    if doing.phase == FAILED:
        return f"{doing.title} failed. {doing.note}".strip()
    return f"The assistant finished {doing.title} in {doing.seconds:.1f} s."


def line_text(doing: Doing | None) -> str:
    """The footer's line for `doing`, or "" when there is nothing to say."""
    if doing is None:
        return ""
    if doing.phase == ASKING:
        return f"Assistant · {doing.title} · waiting for you"
    if doing.phase == RUNNING:
        return f"Assistant · {doing.title}…"
    if doing.phase == FAILED:
        reason = doing.note or "it failed"
        return f"Assistant · {doing.title} · {reason}"
    return f"Assistant · {doing.title} · {doing.seconds:.1f} s"


def line_tone(doing: Doing | None) -> str:
    """The theme colour the footer's line is drawn in: dimmer for a call that only looks."""
    if doing is None:
        return str(Colors.FG_SECONDARY)
    if doing.phase == FAILED:
        return str(Colors.ACCENT_DANGER)
    if doing.phase == ASKING:
        return str(Colors.ACCENT_WARNING)
    return str(Colors.FG_PRIMARY) if doing.changes else str(Colors.FG_SECONDARY)


def _star(box: QRectF, lo: float, hi: float) -> QPainterPath:
    """A four-pointed star with concave sides, in the `lo` to `hi` square of `box`."""
    left = box.left() + box.width() * lo
    top = box.top() + box.height() * lo
    width = box.width() * (hi - lo)
    height = box.height() * (hi - lo)

    def at(across: float, down: float) -> QPointF:
        return QPointF(left + across * width, top + down * height)

    path = QPainterPath()
    path.moveTo(at(0.5, 0.0))
    path.quadTo(at(0.56, 0.44), at(1.0, 0.5))
    path.quadTo(at(0.56, 0.56), at(0.5, 1.0))
    path.quadTo(at(0.44, 0.56), at(0.0, 0.5))
    path.quadTo(at(0.44, 0.44), at(0.5, 0.0))
    path.closeSubpath()
    return path


def sparkle_path(box: QRectF) -> QPainterPath:
    """The assistant's mark in `box`: a large star with a small one at its lower right."""
    path = _star(box, *_LARGE)
    path.addPath(_star(box, *_SMALL))
    return path


def paint_sparkle(painter: QPainter, box: QRectF, color: QColor, scale: float = 1.0) -> None:
    """Draw the mark filling `box`, grown by `scale` about its middle."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if scale != 1.0:
        middle = box.center()
        painter.translate(middle)
        painter.scale(scale, scale)
        painter.translate(-middle)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.fillPath(sparkle_path(box), color)
    painter.restore()


class AssistantChip(QWidget):
    """The assistant's sparkle and a word about it, for a module's top bar.

    It is the quieter sibling of the Academy button: no fill while nothing happens, and it
    only draws attention when the assistant is changing something or needs an answer. With
    no activity to show it hides itself, which is how a window without an assistant (learner
    mode) ends up with nothing in its top bar rather than a dead chip.
    """

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._activity: AgentActivity | None = None
        self._state = IDLE
        self._doing: Doing | None = None
        self._text = presence_text(IDLE, None)
        self._through = 0.0  # milliseconds into the current motion
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        self._beat = QTimer(self)
        self._beat.setInterval(TICK_MS)
        self._beat.timeout.connect(self._tick)
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(SETTLE_MS)
        self._settle.timeout.connect(self._go_quiet)
        theme_manager.theme_changed.connect(self._restyle)
        self.setVisible(False)
        self._enter(IDLE)

    def set_activity(self, activity: AgentActivity | None) -> None:
        """Show `activity`. With None there is no assistant here, so the chip disappears."""
        if self._activity is not None:
            self._activity.moved.disconnect(self._moved)
        self._activity = activity
        if activity is not None:
            activity.moved.connect(self._moved)
        self._doing = None
        self.setVisible(activity is not None)
        self._enter(IDLE)

    @property
    def state(self) -> str:
        """Which state the chip is showing, for a module (or a test) that wants to know."""
        return self._state

    def text(self) -> str:
        """The words beside the mark."""
        return self._text

    def _moved(self, doing: Doing) -> None:
        """One step of a call, on this widget's own thread (a bound method, so PySide6 queues it)."""
        self._doing = doing
        self._enter(presence_state(doing))

    def _go_quiet(self) -> None:
        self._doing = None
        self._enter(IDLE)

    def _enter(self, state: str) -> None:
        changes = self._activity.changes_since_seen if self._activity is not None else 0
        self._state = state
        self._text = presence_text(state, self._doing, changes)
        self.setToolTip(presence_sentence(self._doing))
        self._through = 0.0
        if state == FINISHED:
            self._settle.start()
        else:
            self._settle.stop()
        self._set_moving(state in _MOVING and motion_allowed())
        self.updateGeometry()
        self.update()

    def _set_moving(self, moving: bool) -> None:
        """Keep the timer off unless something is actually moving; an indicator must not cost a core."""
        if moving and self.isVisible():
            self._beat.start()
        else:
            self._beat.stop()

    def _tick(self) -> None:
        self._through += TICK_MS
        if self._state == READING and self._through >= BEAT_MS:
            self._through = BEAT_MS  # one soft beat per call, then steady until the next one
            self._beat.stop()
        self.update()

    def _strength(self) -> float:
        """How lit and how large the mark is this instant, 0 to 1."""
        if not motion_allowed():
            return 1.0  # held still, but lit, so it is clear the assistant is at work
        if self._state == WAITING:
            return breathe_strength(self._through / BREATHE_MS)
        if self._state in (READING, CHANGING):
            return beat_strength(self._through / BEAT_MS)
        if self._state == FINISHED:
            return max(0.0, 1.0 - self._through / SETTLE_MS)
        return 0.0

    def _restyle(self) -> None:
        self.update()

    def sizeHint(self) -> QSize:
        """Just wide enough for the mark and the words; the row gives it the Academy button's height."""
        metrics = QFontMetrics(self.font())
        width = _PAD + _ICON + _GAP + metrics.horizontalAdvance(self._text) + _PAD
        return QSize(width, max(_MIN_HEIGHT, metrics.height() + 12))

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        self._set_moving(self._state in _MOVING and motion_allowed())

    def hideEvent(self, event: Any) -> None:
        self._beat.stop()
        super().hideEvent(event)

    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def paintEvent(self, _event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        tone = QColor(presence_tone(self._state))
        strength = self._strength()
        if self._state != IDLE:
            wash = QPainterPath()
            wash.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), _RADIUS, _RADIUS)
            painter.fillPath(wash, faded(tone, _WASH_ALPHA))
        alpha = int(_RESTING_ALPHA + (255 - _RESTING_ALPHA) * strength)
        box = QRectF(_PAD, (self.height() - _ICON) / 2, _ICON, _ICON)
        paint_sparkle(painter, box, faded(tone, alpha), 1.0 + _GROWTH * strength)
        painter.setPen(faded(tone, alpha))
        words = self.rect().adjusted(_PAD + _ICON + _GAP, 0, -_PAD, 0)
        painter.drawText(words, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), self._text)
        painter.end()


class _Mark(QWidget):
    """The sparkle on its own, small, for the footer's line."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tone = QColor(str(Colors.FG_SECONDARY))
        self.setFixedSize(12, 12)

    def set_tone(self, color: str) -> None:
        self._tone = QColor(color)
        self.update()

    def paintEvent(self, _event: Any) -> None:
        painter = QPainter(self)
        paint_sparkle(painter, QRectF(self.rect()), self._tone)
        painter.end()


class AssistantLine(QWidget):
    """One line naming each assistant call as it runs, for a module's footer.

    Every call shows here, the ones that only look included: being able to watch the
    assistant work is the whole point, and a call hidden because it "only reads" is exactly
    the one someone would want to have seen. A finished call stays for a while so that
    looking away for a moment does not lose it.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._activity: AgentActivity | None = None
        self._doing: Doing | None = None
        self._mark = _Mark(self)
        self._label = QLabel(self)
        self._label.setTextFormat(Qt.TextFormat.PlainText)  # an assistant's words are never markup
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self._mark)
        row.addWidget(self._label)
        self._clear_later = QTimer(self)
        self._clear_later.setSingleShot(True)
        self._clear_later.setInterval(LINGER_MS)
        self._clear_later.timeout.connect(self._clear)
        theme_manager.theme_changed.connect(self._restyle)
        self.setVisible(False)

    def set_activity(self, activity: AgentActivity | None) -> None:
        """Show `activity`; the line stays hidden until there is something to say."""
        if self._activity is not None:
            self._activity.moved.disconnect(self._moved)
        self._activity = activity
        if activity is not None:
            activity.moved.connect(self._moved)
        self._clear()

    def text(self) -> str:
        return self._label.text()

    def _moved(self, doing: Doing) -> None:
        """One step of a call, on this widget's own thread."""
        self._doing = doing
        self._show()
        if doing.finished:
            self._clear_later.start()
        else:
            self._clear_later.stop()

    def _show(self) -> None:
        words = line_text(self._doing)
        self._label.setText(words)
        self._mark.set_tone(line_tone(self._doing))
        self._restyle()
        self.setVisible(bool(words))

    def _clear(self) -> None:
        self._clear_later.stop()
        self._doing = None
        self._label.clear()
        self.setVisible(False)

    def _restyle(self) -> None:
        self._label.setStyleSheet(
            f"QLabel {{ color: {line_tone(self._doing)}; background: transparent; border: none; }}"
        )
        self._mark.set_tone(line_tone(self._doing))


__all__ = [
    "BEAT_MS",
    "BREATHE_MS",
    "CHANGING",
    "FINISHED",
    "IDLE",
    "LINGER_MS",
    "READING",
    "SETTLE_MS",
    "TICK_MS",
    "WAITING",
    "AssistantChip",
    "AssistantLine",
    "beat_strength",
    "breathe_strength",
    "line_text",
    "line_tone",
    "motion_allowed",
    "paint_sparkle",
    "presence_sentence",
    "presence_state",
    "presence_text",
    "presence_tone",
    "sparkle_path",
]
