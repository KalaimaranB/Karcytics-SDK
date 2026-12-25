"""ChoiceChip: a choice as a coloured chip that opens on one click, the same chip in its list."""

from PySide6.QtCore import QEvent, QRect, Qt
from PySide6.QtGui import QColor, QImage, QKeyEvent, QPainter

from karcytics_sdk.plugin import choice_chip
from karcytics_sdk.plugin.choice_chip import (
    Choice,
    ChoiceChip,
    ChoiceMenu,
    chip_size,
    choice_color,
    paint_chip,
)
from karcytics_sdk.plugin.plugin_theme import Colors

CHOICES = [Choice("a", "Alpha", "ACCENT_PRIMARY"), Choice("b", "Beta", "red")]


def test_a_colour_is_a_theme_token_or_a_colour_name(qapp):
    assert choice_color("ACCENT_PRIMARY") == QColor(str(Colors.ACCENT_PRIMARY))
    assert choice_color("red") == QColor("red")


def test_a_chip_is_drawn_at_the_left_of_its_area_at_its_size(qapp):
    image = QImage(300, 40, QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    font = painter.font()
    chip = paint_chip(painter, QRect(10, 0, 200, 40), CHOICES[0], font)
    painter.end()
    assert chip.left() == 10
    assert chip.size() == chip_size("Alpha", font)
    assert abs(chip.center().y() - 20) <= 1


def test_the_list_shows_every_choice_and_emits_the_one_picked(qapp):
    menu = ChoiceMenu(CHOICES, current="a")
    actions = menu.actions()
    assert [a.text() for a in actions] == ["Alpha", "Beta"]
    picked = []
    menu.chosen.connect(picked.append)
    actions[1].trigger()
    assert picked == ["b"]


def test_a_value_set_in_code_is_shown_without_a_signal(qapp):
    chip = ChoiceChip(CHOICES, "a")
    seen = []
    chip.changed.connect(seen.append)
    chip.set_value("b")
    assert chip.value() == "b" and chip.shown().label == "Beta"
    assert chip.accessibleName() == "Beta"
    assert seen == []


def test_nothing_chosen_shows_the_placeholder(qapp):
    chip = ChoiceChip(CHOICES, None, placeholder=Choice("", "Set role", "ACCENT_WARNING"))
    assert chip.shown().label == "Set role"


def test_a_pick_from_the_list_becomes_the_value(qapp, monkeypatch):
    monkeypatch.setattr(choice_chip, "pick_choice", lambda *_args: "b")
    chip = ChoiceChip(CHOICES, "a")
    seen = []
    chip.changed.connect(seen.append)
    chip.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier))
    assert chip.value() == "b"
    assert seen == ["b"]


def test_closing_the_list_or_picking_the_same_value_changes_nothing(qapp, monkeypatch):
    chip = ChoiceChip(CHOICES, "a")
    seen = []
    chip.changed.connect(seen.append)
    for result in (None, "a"):
        monkeypatch.setattr(choice_chip, "pick_choice", lambda *_args, r=result: r)
        chip.open_list()
    assert chip.value() == "a" and seen == []
