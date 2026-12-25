"""A choice shown as a coloured chip that opens on one click, in a table cell or on its own.

The chip looks the same closed and open: the list it opens shows every choice as the same chip,
with the current one ticked, so nothing changes shape when it opens. Use:

- ``ChoiceChip``: the widget, as a table's cell widget or a form's field. One click, Space,
  Return or Down opens the list; ``changed`` carries the value picked.
- ``paint_chip``: draws one, for a table that paints its own cells (a delegate). Open the list
  with ``pick_choice`` when the chip is clicked.
- ``ChoiceMenu``: the list itself.

A choice's colour is a theme token ("ACCENT_PRIMARY"), read when drawing, so a theme change
shows at once; it may instead be a colour Qt knows by name or hex, for data such as a channel's
colour ("red").
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QPoint, QPointF, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget, QWidgetAction

from .components import BioMenu
from .plugin_theme import Colors, theme_manager

CHIP_HEIGHT = 24
_PAD_LEFT, _PAD_RIGHT, _CHEVRON_ROOM = 11, 11, 14
_FILL_ALPHA, _EDGE_ALPHA = 34, 130
_ROW_PAD = 8


@dataclass(frozen=True)
class Choice:
    """One choice: its value, the label on its chip, and its colour (a theme token or a colour)."""

    value: str
    label: str
    color: str = "FG_SECONDARY"


def choice_color(color: str) -> QColor:
    """``color`` as a theme token's colour now, else as a colour name or hex."""
    try:
        return QColor(str(getattr(Colors, color)))
    except AttributeError:
        return QColor(color)


def chip_size(text: str, font: QFont, chevron: bool = True) -> QSize:
    """The size of a chip showing ``text`` in ``font``."""
    room = _CHEVRON_ROOM if chevron else 0
    width = QFontMetrics(_chip_font(font)).horizontalAdvance(text) + _PAD_LEFT + _PAD_RIGHT + room
    return QSize(width, CHIP_HEIGHT)


def paint_chip(painter: QPainter, area: QRect, choice: Choice, font: QFont, *, chevron: bool = True) -> QRect:
    """Draw ``choice``'s chip at ``area``'s left edge, centred down it; the chip's rectangle."""
    text, tone = choice.label, choice_color(choice.color)
    size = chip_size(text, font, chevron)
    chip = QRect(area.left(), area.center().y() - size.height() // 2 + 1, size.width(), size.height())
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(chip, CHIP_HEIGHT / 2, CHIP_HEIGHT / 2)
    painter.fillPath(path, _faded(tone, _FILL_ALPHA))
    painter.setPen(QPen(_faded(tone, _EDGE_ALPHA), 1))
    painter.drawPath(path)
    painter.setFont(_chip_font(font))
    painter.setPen(tone)
    text_rect = chip.adjusted(_PAD_LEFT, 0, -(_PAD_RIGHT + (_CHEVRON_ROOM if chevron else 0)), 0)
    painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter, text)
    if chevron:
        _chevron(painter, QPointF(chip.right() - _PAD_RIGHT - 2, chip.center().y()), tone)
    painter.restore()
    return chip


class _ChipRow(QWidget):
    """One row of a ``ChoiceMenu``: the choice's chip, ticked when current."""

    def __init__(self, menu: ChoiceMenu, action: QWidgetAction, choice: Choice, current: bool):
        super().__init__(menu)
        self._menu, self._action, self._choice, self._current = menu, action, choice, current
        self.setMouseTracking(True)
        self.setMinimumSize(chip_size(choice.label, self.font(), chevron=False) + QSize(56, 12))

    def paintEvent(self, _event: Any) -> None:
        painter = QPainter(self)
        if self._menu.activeAction() is self._action or self.underMouse():
            painter.fillRect(self.rect(), choice_color("BG_LIGHT"))
        area = self.rect().adjusted(_ROW_PAD + 4, 0, 0, 0)
        paint_chip(painter, area, self._choice, self.font(), chevron=False)
        if self._current:
            painter.setPen(choice_color("FG_PRIMARY"))
            tick = self.rect().adjusted(0, 0, -_ROW_PAD - 4, 0)
            painter.drawText(tick, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "✓")

    def enterEvent(self, _event: Any) -> None:
        self._menu.setActiveAction(self._action)
        self._menu.update_rows()

    def leaveEvent(self, _event: Any) -> None:
        self.update()

    def mouseReleaseEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._action.trigger()
            self._menu.close()


class ChoiceMenu(BioMenu):
    """The list a chip opens: every choice as its chip, the current one ticked; ``chosen`` with
    the value picked.
    """

    chosen = Signal(str)

    def __init__(self, choices: Sequence[Choice], current: str | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: list[_ChipRow] = []
        for choice in choices:
            action = QWidgetAction(self)
            row = _ChipRow(self, action, choice, choice.value == current)
            action.setDefaultWidget(row)
            action.setText(choice.label)  # what screen readers and tests see
            action.triggered.connect(lambda _checked=False, v=choice.value: self.chosen.emit(v))
            self.addAction(action)
            self._rows.append(row)
        self.hovered.connect(lambda _action: self.update_rows())

    def update_rows(self) -> None:
        """Redraw the rows, as the highlighted one changes."""
        for row in self._rows:
            row.update()


def pick_choice(choices: Sequence[Choice], current: str | None, parent: QWidget, at: QPoint) -> str | None:
    """Open the list at ``at`` (global) and wait; the value picked, or None if closed."""
    menu = ChoiceMenu(choices, current, parent)
    picked: list[str] = []
    menu.chosen.connect(picked.append)
    menu.exec(at)
    return picked[0] if picked else None


class ChoiceChip(QWidget):
    """A choice as a chip: one click (or Space, Return, Down) opens the list of choices;
    ``changed`` carries the value picked. ``placeholder`` shows while nothing is chosen.
    """

    changed = Signal(str)

    def __init__(
        self,
        choices: Sequence[Choice],
        value: str | None = None,
        parent: QWidget | None = None,
        placeholder: Choice | None = None,
    ) -> None:
        super().__init__(parent)
        self._choices = list(choices)
        self._value = value
        self._placeholder = placeholder or Choice("", "Choose…", "FG_SECONDARY")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(CHIP_HEIGHT + 4)
        theme_manager.subscribe(self.update)  # its colours are read when it paints
        self._update_names()

    def value(self) -> str | None:
        """The value chosen (None for none)."""
        return self._value

    def set_value(self, value: str | None) -> None:
        """Show ``value`` as chosen, without emitting ``changed``."""
        self._value = value
        self._update_names()
        self.updateGeometry()
        self.update()

    def shown(self) -> Choice:
        """The choice on the chip: the chosen one, else the placeholder."""
        return next((c for c in self._choices if c.value == self._value), self._placeholder)

    def sizeHint(self) -> QSize:
        widest = max(
            (chip_size(c.label, self.font()).width() for c in [*self._choices, self._placeholder]),
            default=0,
        )
        return QSize(widest + 8, CHIP_HEIGHT + 8)

    def paintEvent(self, _event: Any) -> None:
        painter = QPainter(self)
        choice = self.shown()
        chip = paint_chip(painter, self.rect().adjusted(4, 0, 0, 0), choice, self.font())
        if self.hasFocus():
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(choice_color("BORDER_FOCUS"), 1.5))
            painter.drawRoundedRect(chip.adjusted(-2, -2, 2, 2), CHIP_HEIGHT / 2 + 2, CHIP_HEIGHT / 2 + 2)

    def mousePressEvent(self, event: Any) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.open_list()
        else:
            super().mousePressEvent(event)

    def keyPressEvent(self, event: Any) -> None:
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Down):
            self.open_list()
        else:
            super().keyPressEvent(event)

    def open_list(self) -> None:
        """Open the list under the chip; a choice picked becomes the value and is emitted."""
        picked = pick_choice(self._choices, self._value, self, self.mapToGlobal(QPoint(4, self.height())))
        if picked is not None and picked != self._value:
            self.set_value(picked)
            self.changed.emit(picked)

    def _update_names(self) -> None:
        self.setAccessibleName(self.shown().label)
        self.setToolTip(f"{self.shown().label}: click to change")


def _chip_font(font: QFont) -> QFont:
    bold = QFont(font)
    bold.setBold(True)
    return bold


def _faded(color: QColor, alpha: int) -> QColor:
    faded = QColor(color)
    faded.setAlpha(alpha)
    return faded


def _chevron(painter: QPainter, centre: QPointF, color: QColor) -> None:
    path = QPainterPath()
    path.moveTo(centre.x() - 4, centre.y() - 2)
    path.lineTo(centre.x(), centre.y() + 2)
    path.lineTo(centre.x() + 4, centre.y() - 2)
    pen = QPen(color, 1.8)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.drawPath(path)
