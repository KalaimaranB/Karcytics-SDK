"""The challenge panel and the catalog's challenge cards, driven as a learner would."""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtWidgets import QPushButton, QWidget

from karcytics_sdk.academy.roadmaps import Node, Roadmap, Stage
from karcytics_sdk.plugin import challenge_panel as panel_module
from karcytics_sdk.plugin.academy_challenge_cards import challenge_section, track_tags
from karcytics_sdk.plugin.challenge_panel import ChallengePanel, Workspace, open_challenge, show_challenge
from karcytics_sdk.plugin.challenges import (
    ArtifactCheck,
    Challenge,
    ChallengeLog,
    ChallengeTask,
    ChoiceAnswer,
    NumberInBand,
    StateCheck,
)
from karcytics_sdk.plugin.tutorial_models import IValidator


class HasGate(IValidator):
    def validate(self, app_state: Any) -> bool:
        return bool(app_state and app_state.get("gated"))


def make_challenge(**overrides: Any) -> Challenge:
    tasks = [
        ChallengeTask(
            "pick",
            "Which control is missing?",
            ChoiceAnswer(("FMO", "Isotype", "Unstained"), frozenset({0})),
            hints=["Think about spread.", "Fluorescence minus one."],
            explanation="The FMO shows where the gate goes.",
        ),
        ChallengeTask("percent", "What share is positive?", NumberInBand(10, 14, unit="%")),
        ChallengeTask("gate", "Gate the live cells.", StateCheck(HasGate())),
    ]
    values: dict[str, Any] = {
        "id": "ch1",
        "title": "The missing control",
        "brief": "A collaborator sent these files.",
        "tasks": tasks,
        "badge_reward": "Control freak",
        "reveal_after": 2,
        "estimated_minutes": 15,
    }
    values.update(overrides)
    return Challenge(**values)


@pytest.fixture
def state() -> dict[str, Any]:
    return {}


@pytest.fixture
def panel(state) -> ChallengePanel:
    return ChallengePanel(make_challenge(), ChallengeLog(), Workspace(state=lambda: state))


def test_a_wrong_choice_counts_and_the_right_one_solves(panel):
    card = panel.cards[0]
    card.submit()  # nothing picked: asked to pick, not counted
    assert card.feedback.text() == "Pick an option first."
    assert panel._log.task("ch1", "pick").attempts == 0
    card._options[1].setChecked(True)
    card.submit()
    assert panel._log.task("ch1", "pick").attempts == 1
    assert card.feedback.property("state") == "wrong"
    card._options[0].setChecked(True)
    card.submit()
    assert card.is_solved
    assert not card.check_button.isVisibleTo(panel)
    assert panel.progress_label.text() == "1 of 3 solved"


def test_hints_come_one_at_a_time_and_stop_at_the_last(panel):
    card = panel.cards[0]
    card.show_hint()
    assert "Hint 1" in card.hints_label.text() and "Hint 2" not in card.hints_label.text()
    card.show_hint()
    assert "Hint 2" in card.hints_label.text()
    assert not card.hint_button.isVisibleTo(panel)


def test_the_explanation_opens_after_enough_wrong_answers_without_solving(panel):
    card = panel.cards[0]
    assert not card.reveal_button.isVisibleTo(panel)
    card._options[2].setChecked(True)
    card.submit()
    card.submit()
    assert card.reveal_button.isVisibleTo(panel)
    card.reveal()
    assert card.explanation.isVisibleTo(panel)
    assert not card.is_solved


def test_solving_every_task_completes_once_and_earns_the_badge(panel, state):
    done: list[str] = []
    panel.completed.connect(done.append)
    pick, percent, gate = panel.cards
    pick._options[0].setChecked(True)
    pick.submit()
    assert percent.number_input is not None
    percent.number_input.setText("12,5 %")
    percent.submit()
    gate.submit()
    assert not gate.is_solved
    state["gated"] = True
    gate.submit()
    assert done == ["ch1"]
    assert panel.banner.isVisibleTo(panel)
    assert [b["label"] for b in panel._log.badges()] == ["Control freak"]


def test_reopening_restores_where_the_learner_was(state):
    log = ChallengeLog()
    first = ChallengePanel(make_challenge(), log, Workspace(state=lambda: state))
    first.cards[0]._options[0].setChecked(True)
    first.cards[0].submit()
    first.cards[1].show_hint()  # no hints on this task: nothing to show
    again = ChallengePanel(make_challenge(), log)
    assert again.cards[0].is_solved
    assert again.cards[0].feedback.property("state") == "correct"
    assert again.progress_label.text() == "1 of 3 solved"


def test_an_exported_file_is_checked_after_picking_it(tmp_path):
    good = tmp_path / "stats.csv"
    good.write_text("live,82\n")
    task = ChallengeTask("file", "Export the statistics.", ArtifactCheck(lambda p: "live" in p.read_text(), (".csv",)))
    challenge_panel = ChallengePanel(make_challenge(tasks=[task]), ChallengeLog())
    card = challenge_panel.cards[0]
    card.submit()
    assert card.feedback.text() == "Pick the file you exported."
    card.set_file(str(good))
    card.submit()
    assert card.is_solved


def test_a_checker_that_raises_is_a_wrong_answer_not_a_crash():
    task = ChallengeTask("t", "Q", StateCheck(HasGate()))
    challenge_panel = ChallengePanel(make_challenge(tasks=[task]), ChallengeLog(), Workspace(state=lambda: 1 / 0))
    challenge_panel.cards[0].submit()
    assert "couldn't run" in challenge_panel.cards[0].feedback.text()


def test_folding_keeps_only_the_header():
    host = QWidget()
    host.resize(900, 700)
    challenge_panel = ChallengePanel(make_challenge(), ChallengeLog(), parent=host)
    challenge_panel.dock_right()
    assert challenge_panel.height() == 700 - 32
    challenge_panel.set_collapsed(True)
    assert not challenge_panel.body.isVisibleTo(challenge_panel)
    assert challenge_panel.height() < 200
    assert challenge_panel.x() == 900 - challenge_panel.width() - 16


class FakeManager:
    def __init__(self) -> None:
        self.challenges = ChallengeLog()


def test_show_challenge_opens_one_panel_per_module_panel(monkeypatch):
    manager = FakeManager()
    manager.challenges.register("flow", make_challenge())
    manager.challenges.register("flow", make_challenge(id="ch2", title="Second"))
    monkeypatch.setattr(panel_module, "tutorial_manager", manager)
    host = QWidget()
    host.resize(900, 700)
    first = show_challenge(host, "ch1")
    assert show_challenge(host, "ch1") is first
    second = show_challenge(host, "ch2")
    assert second is not None and second is not first
    assert [p.challenge.id for p in host.findChildren(ChallengePanel)] == ["ch2"]


def test_show_challenge_says_so_for_an_unknown_id(monkeypatch):
    told: list[str] = []
    monkeypatch.setattr(panel_module, "tutorial_manager", FakeManager())
    monkeypatch.setattr(panel_module, "show_info", lambda _parent, _title, text: told.append(text))
    assert show_challenge(QWidget(), "nope") is None
    assert told


def test_open_challenge_lets_the_module_set_up_first():
    started: list[str] = []

    class Panel(QWidget):
        def start_academy_challenge(self, challenge_id: str) -> None:
            started.append(challenge_id)

    open_challenge(Panel(), "ch1")
    assert started == ["ch1"]


def test_the_catalog_lists_a_modules_challenges_with_their_state():
    log = ChallengeLog()
    log.register("flow", make_challenge())
    log.register("other", make_challenge(id="elsewhere"))
    opened: list[str] = []
    assert challenge_section(log, "nobody", opened.append) is None
    section = challenge_section(log, "flow", opened.append, {"ch1": "Conventional track \u00b7 AX"})
    assert section is not None
    buttons = section.findChildren(QPushButton)
    assert [b.text() for b in buttons] == ["Start"]
    buttons[0].click()
    assert opened == ["ch1"]
    log.record_attempt(log.get("ch1"), "pick", ok=False)  # type: ignore[arg-type]
    section = challenge_section(log, "flow", opened.append)
    assert section is not None
    assert [b.text() for b in section.findChildren(QPushButton)] == ["Continue"]


def test_track_tags_name_the_stage_and_code():
    roadmap = Roadmap(
        "expert",
        "Expert",
        "flow",
        stages=(
            Stage("trunk", "Foundations", kind="trunk", nodes=(Node("c1", code="F1"),)),
            Stage("spectral", "Spectral track", nodes=(Node("c2", code="B2"), Node("c1", code="X"))),
        ),
    )
    assert track_tags([roadmap]) == {"c1": "Foundations \u00b7 F1", "c2": "Spectral track \u00b7 B2"}


def test_the_panel_follows_its_hosts_height():
    host = QWidget()
    host.resize(900, 700)
    challenge_panel = ChallengePanel(make_challenge(), ChallengeLog(), parent=host)
    challenge_panel.dock_right()
    host.show()  # a hidden widget's resize event waits until it is shown
    host.resize(900, 500)
    assert challenge_panel.height() == 500 - 32


def test_node_places_is_what_the_hub_shows_on_a_workflow():
    from karcytics_sdk.academy.roadmaps import node_places

    roadmap = Roadmap("r", "R", "flow", stages=(Stage("s", "Spectral", nodes=(Node("b2", code="B2"),)),))
    assert node_places([roadmap]) == {"b2": "Spectral \u00b7 B2"}
