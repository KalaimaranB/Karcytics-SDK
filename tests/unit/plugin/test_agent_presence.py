"""AssistantChip and AssistantLine: showing what the assistant is doing, in the window."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from karcytics_sdk.plugin.agent import ASKING, DONE, FAILED, RUNNING, AgentEvent
from karcytics_sdk.plugin.agent_activity import AgentActivity, Doing
from karcytics_sdk.plugin.agent_presence import (
    BEAT_MS,
    CHANGING,
    FINISHED,
    IDLE,
    READING,
    WAITING,
    AssistantChip,
    AssistantLine,
    beat_strength,
    breathe_strength,
    line_text,
    line_tone,
    motion_allowed,
    paint_sparkle,
    presence_sentence,
    presence_state,
    presence_text,
    presence_tone,
    sparkle_path,
)
from karcytics_sdk.plugin.components import BioFooter
from karcytics_sdk.plugin.plugin_theme import Colors


def _event(phase, title="Looking", changes=False, note="", seconds=0.0):
    return AgentEvent("look", title, "read", phase, changes, seconds, note)


def test_the_beat_is_a_strong_beat_a_lighter_one_and_then_rest():
    assert beat_strength(0.0) == pytest.approx(0.0, abs=1e-6)
    assert beat_strength(0.06) == pytest.approx(1.0, abs=1e-6)  # the top of the first beat
    assert beat_strength(0.15) == 0.0  # between the two
    assert beat_strength(0.23) == pytest.approx(0.55, abs=1e-6)  # the lighter second beat
    assert beat_strength(0.5) == 0.0 and beat_strength(0.95) == 0.0  # the long rest


def test_the_beat_repeats_every_cycle():
    assert beat_strength(1.06) == pytest.approx(beat_strength(0.06))
    assert beat_strength(-0.94) == pytest.approx(beat_strength(0.06))


def test_the_breathe_goes_in_and_out_without_ever_going_dark():
    assert breathe_strength(0.0) == pytest.approx(0.0, abs=1e-6)
    assert breathe_strength(0.5) == pytest.approx(1.0, abs=1e-6)
    assert breathe_strength(1.0) == pytest.approx(0.0, abs=1e-6)
    assert all(0.0 <= breathe_strength(n / 20) <= 1.0 for n in range(21))


def test_each_step_of_a_call_has_its_own_state():
    assert presence_state(None) == IDLE
    assert presence_state(Doing("Looking", RUNNING, False)) == READING
    assert presence_state(Doing("Cutting", RUNNING, True)) == CHANGING
    assert presence_state(Doing("Cutting", ASKING, True)) == WAITING
    assert presence_state(Doing("Cutting", DONE, True)) == FINISHED
    assert presence_state(Doing("Cutting", FAILED, True)) == FINISHED


def test_the_words_name_the_action_the_wait_or_what_changed():
    assert presence_text(IDLE, None) == "Assistant"
    assert presence_text(READING, Doing("Looking", RUNNING, False)) == "Looking"
    assert presence_text(WAITING, Doing("Cutting", ASKING, True)) == "Needs you"
    assert presence_text(FINISHED, Doing("Cutting", DONE, True), 3) == "3 changes"
    assert presence_text(FINISHED, Doing("Cutting", DONE, True), 1) == "1 change"
    assert presence_text(FINISHED, Doing("Looking", DONE, False), 0) == "Done"


def test_only_a_changing_call_or_a_wait_takes_a_colour_of_its_own():
    assert presence_tone(IDLE) == str(Colors.FG_SECONDARY)
    assert presence_tone(CHANGING) == str(Colors.ACCENT_PRIMARY)
    assert presence_tone(WAITING) == str(Colors.ACCENT_WARNING)


def test_the_tooltip_says_what_is_happening_in_a_sentence():
    assert "not doing anything" in presence_sentence(None)
    assert presence_sentence(Doing("Cutting", RUNNING, True)).startswith("The assistant is changing")
    assert presence_sentence(Doing("Looking", RUNNING, False)).startswith("The assistant is reading")
    assert presence_sentence(Doing("Cutting", ASKING, True, "May it cut?")) == "May it cut?"
    assert presence_sentence(Doing("Cutting", FAILED, True, "no sample")) == "Cutting failed. no sample"
    assert "2.1 s" in presence_sentence(Doing("Cutting", DONE, True, seconds=2.1))


def test_the_footer_line_names_every_call_and_keeps_the_result():
    assert line_text(None) == ""
    assert line_text(Doing("Drawing gate 'CD3+'", RUNNING, True)) == "Assistant · Drawing gate 'CD3+'…"
    assert line_text(Doing("Added 'CD3+'", DONE, True, seconds=2.12)) == "Assistant · Added 'CD3+' · 2.1 s"
    assert line_text(Doing("Added 'CD3+'", FAILED, True, "no sample")) == "Assistant · Added 'CD3+' · no sample"
    assert "waiting for you" in line_text(Doing("Cutting", ASKING, True))


def test_a_call_that_only_looks_is_drawn_dimmer_and_a_failure_in_the_error_colour():
    assert line_tone(Doing("Looking", RUNNING, False)) == str(Colors.FG_SECONDARY)
    assert line_tone(Doing("Cutting", RUNNING, True)) == str(Colors.FG_PRIMARY)
    assert line_tone(Doing("Cutting", FAILED, True, "no sample")) == str(Colors.ACCENT_DANGER)


def test_the_mark_is_drawn_from_a_path_so_it_takes_the_theme_colours(qapp):
    path = sparkle_path(QRectF(0, 0, 40, 40))
    bounds = path.boundingRect()
    assert bounds.width() == pytest.approx(40.0) and bounds.height() == pytest.approx(40.0)
    image = QImage(40, 40, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    paint_sparkle(painter, QRectF(0, 0, 40, 40), QColor("#ff0000"))
    painter.end()
    assert QColor(image.pixel(14, 14)).red() == 255  # the large star's middle is filled


def test_motion_stops_when_the_machine_asks_for_no_animation(monkeypatch):
    monkeypatch.delenv("KARCYTICS_REDUCED_MOTION", raising=False)
    assert motion_allowed()
    for value in ("1", "true", "YES"):
        monkeypatch.setenv("KARCYTICS_REDUCED_MOTION", value)
        assert not motion_allowed()
    monkeypatch.setenv("KARCYTICS_REDUCED_MOTION", "0")
    assert motion_allowed()


def test_a_window_without_an_assistant_shows_no_chip_at_all(qapp):
    """Learner mode has no assistant, so it must get nothing rather than a dead chip."""
    chip = AssistantChip()
    chip.set_activity(None)
    assert not chip.isVisibleTo(chip)
    chip.set_activity(AgentActivity())
    assert chip.isVisibleTo(chip)


def test_the_chip_follows_the_call_through_its_states(qapp):
    activity = AgentActivity()
    chip = AssistantChip()
    chip.set_activity(activity)
    assert chip.state == IDLE and chip.text() == "Assistant"

    activity.watch(_event(RUNNING, "Drawing gate 'CD3+'", changes=True))
    assert chip.state == CHANGING and chip.text() == "Drawing gate 'CD3+'"

    activity.watch(_event(ASKING, "Drawing gate 'CD3+'", changes=True, note="May it draw?"))
    assert chip.state == WAITING and chip.text() == "Needs you"
    assert chip.toolTip() == "May it draw?"

    activity.watch(_event(DONE, "Drawing gate 'CD3+'", changes=True, seconds=1.0))
    assert chip.state == FINISHED and chip.text() == "1 change"


def test_the_chip_goes_quiet_again_once_a_finished_call_has_settled(qapp):
    activity = AgentActivity()
    chip = AssistantChip()
    chip.set_activity(activity)
    activity.watch(_event(DONE, "Looking", seconds=0.2))
    assert chip.state == FINISHED
    chip._go_quiet()  # what the settle timer does once its two seconds are up
    assert chip.state == IDLE and chip.text() == "Assistant"


def test_the_chip_never_runs_a_timer_while_nothing_is_happening(qapp):
    """An indicator must not cost a core just by being there."""
    activity = AgentActivity()
    chip = AssistantChip()
    chip.set_activity(activity)
    chip.show()
    assert not chip._beat.isActive()
    activity.watch(_event(RUNNING, "Cutting", changes=True))
    assert chip._beat.isActive()
    activity.watch(_event(DONE, "Cutting", changes=True, seconds=0.5))
    chip._go_quiet()
    assert not chip._beat.isActive()
    chip.hide()


def test_a_hidden_chip_stops_beating_and_starts_again_when_shown(qapp):
    activity = AgentActivity()
    chip = AssistantChip()
    chip.set_activity(activity)
    chip.show()
    activity.watch(_event(RUNNING, "Cutting", changes=True))
    chip.hide()
    assert not chip._beat.isActive()
    chip.show()
    assert chip._beat.isActive()
    chip.hide()


def test_a_call_that_only_looks_beats_once_and_then_holds_still(qapp):
    activity = AgentActivity()
    chip = AssistantChip()
    chip.set_activity(activity)
    chip.show()
    activity.watch(_event(RUNNING, "Looking"))
    assert chip._beat.isActive()
    for _ in range(int(BEAT_MS / 70) + 1):
        chip._tick()
    assert not chip._beat.isActive() and chip._strength() == 0.0
    chip.hide()


def test_the_chip_tells_the_module_it_was_clicked(qapp):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    chip = AssistantChip()
    chip.set_activity(AgentActivity())
    clicks = []
    chip.clicked.connect(lambda: clicks.append(True))
    press = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(5, 5),
        QPointF(5, 5),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    chip.mousePressEvent(press)
    assert clicks == [True]
    assert chip.cursor().shape() == Qt.CursorShape.PointingHandCursor


def test_the_footer_line_appears_for_every_call_and_clears_after_a_while(qapp):
    activity = AgentActivity()
    line = AssistantLine()
    line.set_activity(activity)
    assert not line.isVisibleTo(line)

    activity.watch(_event(RUNNING, "Looking"))  # a read-only call shows too
    assert line.isVisibleTo(line) and line.text() == "Assistant · Looking…"

    activity.watch(_event(DONE, "Looked", seconds=2.1))
    assert line.text() == "Assistant · Looked · 2.1 s"
    line._clear()  # what the twenty-second timer does
    assert not line.isVisibleTo(line) and line.text() == ""


def test_the_footer_line_never_reads_an_assistants_words_as_markup(qapp):
    from PySide6.QtCore import Qt

    activity = AgentActivity()
    line = AssistantLine()
    line.set_activity(activity)
    activity.watch(_event(FAILED, "<b>Cutting</b>", changes=True, note="no sample"))
    assert line._label.textFormat() == Qt.TextFormat.PlainText
    assert "<b>Cutting</b>" in line.text()


def test_a_module_can_put_its_own_line_in_the_footer(qapp):
    footer = BioFooter()
    line = AssistantLine()
    footer.add_item(line)
    row = footer.layout()
    assert row.indexOf(line) == row.indexOf(footer.message_label) + 1
    assert row.indexOf(line) < row.indexOf(footer.license_label)
    assert footer.message_label.text() and footer.copyright_label.text()
