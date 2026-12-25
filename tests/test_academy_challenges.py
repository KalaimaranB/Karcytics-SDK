"""Academy challenges: the checkers, the challenge model and the progress log."""

from __future__ import annotations

from typing import Any

import pytest

from karcytics_sdk.plugin.challenges import (
    ArtifactCheck,
    Challenge,
    ChallengeLog,
    ChallengeTask,
    CheckResult,
    ChoiceAnswer,
    NumberInBand,
    StateCheck,
    challenge_ids,
    parse_number,
)
from karcytics_sdk.plugin.tutorial_models import IValidator, ValidationFailure


class _HasGate(IValidator):
    def validate(self, app_state: Any) -> bool:
        return bool(app_state and app_state.get("gate"))

    def describe_failure(self, app_state: Any) -> ValidationFailure | None:
        return ValidationFailure("Draw the lymphocyte gate first.")


def _challenge(**kw: Any) -> Challenge:
    tasks = [
        ChallengeTask(
            "share", "What share are CD4+?", NumberInBand(30, 40, "%"), hints=["Gate on CD3 first.", "Then CD4."]
        ),
        ChallengeTask("why", "Which control?", ChoiceAnswer(("FMO", "Isotype", "Unstained"), frozenset({0}))),
    ]
    return Challenge("ch", "The case", "A collaborator sent files.", tasks, **kw)


@pytest.mark.parametrize(
    ("typed", "value"),
    [
        ("12.5", 12.5),
        ("12,5 %", 12.5),
        ("about 3e4 events", 30000.0),
        ("\u22122", -2.0),
        (7, 7.0),
        ("n/a", None),
        (True, None),
        (float("nan"), None),
    ],
)
def test_parse_number_reads_what_people_type(typed: Any, value: float | None) -> None:
    assert parse_number(typed) == value


def test_number_in_band_says_which_side() -> None:
    band = NumberInBand(30, 40, too_low="Too few.", too_high="Too many.")
    assert band.check("35%").ok
    assert band.check("29.9") == CheckResult(False, "Too few.")
    assert band.check(41) == CheckResult(False, "Too many.")
    assert not band.check("lots").ok
    with pytest.raises(ValueError):
        NumberInBand(5, 1)


def test_choice_answer_needs_exactly_the_right_options() -> None:
    single = ChoiceAnswer(("a", "b", "c"), frozenset({1}))
    assert single.check([1]).ok and not single.check([0]).ok and not single.check([]).ok
    assert not single.check(None).ok and not single.multiple
    several = ChoiceAnswer(("a", "b", "c"), frozenset({0, 2}))
    assert several.multiple and several.check({2, 0}).ok and not several.check([0]).ok
    with pytest.raises(ValueError):
        ChoiceAnswer(("a", "b"), frozenset({2}))


def test_state_check_passes_on_the_validators_reason() -> None:
    check = StateCheck(_HasGate())
    assert check.check(None, {"gate": True}).ok
    assert check.check(None, {}) == CheckResult(False, "Draw the lymphocyte gate first.")


def test_artifact_check_reads_the_picked_file(tmp_path) -> None:
    good = tmp_path / "stats.csv"
    good.write_text("population,share\nCD4,35\n", encoding="utf-8")
    other = tmp_path / "stats.txt"
    other.write_text("x", encoding="utf-8")
    check = ArtifactCheck(lambda p: "CD4" in p.read_text(encoding="utf-8"), suffixes=(".csv",))
    assert check.check(str(good)).ok
    assert not check.check(str(other)).ok  # wrong type
    assert not check.check(str(tmp_path / "missing.csv")).ok
    assert not check.check("").ok
    detailed = ArtifactCheck(lambda p: CheckResult(False, "The CD8 row is missing."))
    assert detailed.check(str(good)).message == "The CD8 row is missing."


def test_a_challenge_checks_its_own_shape() -> None:
    assert _challenge().task("why") is not None and _challenge().task("nope") is None
    with pytest.raises(ValueError):
        Challenge("x", "X", "b", [])
    with pytest.raises(ValueError):
        _challenge(difficulty="brutal")
    task = ChallengeTask("t", "?", NumberInBand(0, 1))
    with pytest.raises(ValueError):
        Challenge("x", "X", "b", [task, task])
    with pytest.raises(ValueError):
        challenge_ids([_challenge(), _challenge()])


def test_the_log_counts_attempts_hints_and_reveals() -> None:
    saved: list[int] = []
    log = ChallengeLog(on_change=lambda: saved.append(1))
    challenge = _challenge(reveal_after=2)
    assert not log.started("ch")
    log.record_attempt(challenge, "share", ok=False)
    assert not log.reveal(challenge, "share")  # one wrong attempt isn't enough
    log.record_attempt(challenge, "share", ok=False)
    assert log.reveal(challenge, "share") and log.task("ch", "share").revealed
    assert log.record_hint(challenge, "share") == 1
    assert log.record_hint(challenge, "share") == 2
    assert log.record_hint(challenge, "share") == 2  # no more hints than the task has
    assert not log.solved("ch")
    log.record_attempt(challenge, "share", ok=True)
    log.record_attempt(challenge, "why", ok=True)
    assert log.solved("ch") and log.task("ch", "share").attempts == 2
    assert saved  # every change asked to be saved
    with pytest.raises(KeyError):
        log.record_attempt(challenge, "nope", ok=True)


def test_the_log_round_trips_and_shrugs_off_damage() -> None:
    log = ChallengeLog()
    log.record_attempt(_challenge(), "share", ok=True)
    again = ChallengeLog(log.to_dict())
    assert again.solved_tasks("ch") == {"share"} and again.to_dict() == log.to_dict()
    assert log.to_dict()["ch"]["solved"] is False and log.to_dict()["ch"]["total"] == 2
    damaged = ChallengeLog({"ch": {"total": "two", "tasks": {"share": "yes", 3: {}}}, "bad": [], 4: {}})
    assert damaged.solved_tasks("ch") == set() and not damaged.solved("ch") and not damaged.started("bad")
    log.reset("ch")
    assert not log.started("ch")


def test_the_log_is_the_registry_of_each_modules_challenges() -> None:
    log = ChallengeLog()
    first, second = _challenge(), _challenge()
    second.id = "b"
    log.register("flow", first)
    log.register("other", second)
    assert log.for_module("flow") == [first]
    assert log.get("b") is second and log.get("ch") is first
    assert log.get("missing") is None


def test_solving_every_task_keeps_the_badge_and_when_it_came() -> None:
    log = ChallengeLog()
    challenge = _challenge(badge_reward="Sharp eyes")
    for task in challenge.tasks:
        assert log.badges() == []
        log.record_attempt(challenge, task.id, ok=True)
    [badge] = log.badges()
    assert badge["id"] == challenge.id and badge["label"] == "Sharp eyes" and badge["earned_at"]
    again = ChallengeLog(log.to_dict())
    assert again.badges() == [badge]
