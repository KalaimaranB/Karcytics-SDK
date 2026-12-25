"""The Hub asking a module to open a course or challenge from a roadmap station."""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtWidgets import QApplication, QWidget

from karcytics_sdk.plugin import academy_driver
from karcytics_sdk.plugin.academy_intent import AcademyIntents
from karcytics_sdk.plugin.ui_daemon_runtime import RequestDispatcher


def _settle() -> None:
    for _ in range(3):
        QApplication.processEvents()


def test_a_request_before_the_panel_waits_and_only_the_latest_runs():
    dispatcher = RequestDispatcher()
    intents = AcademyIntents(dispatcher)
    ran: list[tuple[str, str]] = []
    first = dispatcher.dispatch({"method": "academy_open", "kwargs": {"kind": "course", "id": "a1"}})
    dispatcher.dispatch({"method": "academy_open", "kwargs": {"kind": "challenge", "id": "ax1"}})
    assert first == {"status": "ok"}
    assert intents.pending == ("challenge", "ax1")
    intents.attach(lambda kind, item_id: ran.append((kind, item_id)))
    assert ran == []  # after the reply has gone back, on the next tick
    _settle()
    assert ran == [("challenge", "ax1")]
    dispatcher.dispatch({"method": "academy_open", "kwargs": {"kind": "course", "id": "b2"}})
    _settle()
    assert ran[-1] == ("course", "b2")


def test_a_malformed_request_is_an_error_reply():
    dispatcher = RequestDispatcher()
    intents = AcademyIntents(dispatcher)
    reply = dispatcher.dispatch({"method": "academy_open", "kwargs": {"kind": "quiz", "id": "x"}})
    assert "error" in reply
    assert intents.pending is None


class FakeManager:
    def __init__(self, attempt: dict[str, Any] | None = None) -> None:
        self.attempt = attempt
        self.started: list[str] = []

    def get_courses_for_module(self, _module_id: str) -> list[Any]:
        return [type("C", (), {"id": "a1"})()]

    def get_in_progress(self, _course_id: str) -> dict[str, Any] | None:
        return self.attempt

    def start_course_confirmed(self, course_id: str) -> None:
        self.started.append(course_id)


class Panel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, ...]] = []

    def start_academy_course(self, course_id: str) -> None:
        self.calls.append(("start", course_id))

    def resume_academy_course(self, course_id: str, _attempt: dict[str, Any]) -> None:
        self.calls.append(("resume", course_id))

    def start_academy_challenge(self, challenge_id: str) -> None:
        self.calls.append(("challenge", challenge_id))


@pytest.mark.parametrize(
    ("attempt", "kind", "item", "expected"),
    [
        (None, "course", "a1", ("start", "a1")),
        ({"step_number": 3}, "course", "a1", ("resume", "a1")),
        (None, "challenge", "ax1", ("challenge", "ax1")),
    ],
)
def test_opening_an_item_starts_resumes_or_opens_the_challenge(monkeypatch, attempt, kind, item, expected):
    monkeypatch.setattr(academy_driver, "tutorial_manager", FakeManager(attempt))
    panel = Panel()
    academy_driver.open_academy_item(QWidget(), panel, kind, item)
    assert panel.calls == [expected]


def test_an_unknown_course_says_so(monkeypatch):
    told: list[str] = []
    monkeypatch.setattr(academy_driver, "tutorial_manager", FakeManager())
    monkeypatch.setattr(academy_driver, "show_info", lambda _w, _t, text: told.append(text))
    panel = Panel()
    academy_driver.open_academy_item(QWidget(), panel, "course", "gone")
    assert told and panel.calls == []
