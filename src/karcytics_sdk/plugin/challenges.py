"""Academy challenges: a scenario and a few tasks the learner solves in the ordinary UI.

A course walks the learner through steps; a challenge only sets the problem. Its ``brief`` tells
the story ("a collaborator sent these files..."), and its tasks are answered in any order, each
checked by an ``IAnswerChecker`` when the learner presses *Check*:

* ``ChoiceAnswer``: pick the right option (or options);
* ``NumberInBand``: type a number, right if it falls in a band (bands come from the spread of
  several sensible reference solutions, because learners' gates differ);
* ``StateCheck``: the workspace itself is in the right state, judged by an ``IValidator``, the
  same validators courses use;
* ``ArtifactCheck``: a file the learner exported is right.

Checkers run in the module, against its own state. Hints are revealed one at a time and counted;
after ``reveal_after`` wrong attempts the learner may see the explanation, which doesn't count as
solving the task. ``ChallengeLog`` keeps where the learner stands: the ``challenges`` block of the
module's ``progress.json``, which ``karcytics_sdk.academy.roadmaps.Progress`` reads, so a solved
challenge counts on a roadmap.
"""

from __future__ import annotations

import math
import re
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar, Literal

from .tutorial_models import IValidator

AnswerKind = Literal["choice", "number", "state", "artifact"]
Difficulty = Literal["easy", "medium", "hard"]
DIFFICULTIES: tuple[Difficulty, ...] = ("easy", "medium", "hard")
MIN_CHOICES = 2


@dataclass(frozen=True)
class CheckResult:
    """Whether an answer is right, and what to tell the learner either way."""

    ok: bool
    message: str = ""


class IAnswerChecker(ABC):
    """Decides whether a task is solved. ``kind`` tells the challenge panel how to ask."""

    kind: ClassVar[AnswerKind]

    @abstractmethod
    def check(self, answer: Any, app_state: Any = None, context: Any = None) -> CheckResult:
        """Judge ``answer`` (what the learner entered, if the kind asks for one) or the state."""


@dataclass(frozen=True)
class ChoiceAnswer(IAnswerChecker):
    """Pick the right option, or every right option when there are several."""

    kind: ClassVar[AnswerKind] = "choice"
    choices: tuple[str, ...]
    correct: frozenset[int]
    wrong_message: str = "Not quite. Look again at what the data shows."

    def __post_init__(self) -> None:
        if len(self.choices) < MIN_CHOICES:
            raise ValueError("a choice needs at least two options")
        if not self.correct or not all(0 <= i < len(self.choices) for i in self.correct):
            raise ValueError("the correct options must be among the choices")

    @property
    def multiple(self) -> bool:
        """Whether more than one option is right (the panel then offers checkboxes)."""
        return len(self.correct) > 1

    def check(self, answer: Any, app_state: Any = None, context: Any = None) -> CheckResult:
        """Right when exactly the correct options are picked."""
        try:
            picked = {int(i) for i in answer}
        except (TypeError, ValueError):
            return CheckResult(False, "Pick an option first.")
        if not picked:
            return CheckResult(False, "Pick an option first.")
        return CheckResult(True) if picked == set(self.correct) else CheckResult(False, self.wrong_message)


_NUMBER = re.compile(r"[-+]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][-+]?\d+)?")


def parse_number(answer: Any) -> float | None:
    """A number from what the learner typed ("12.5", "12,5 %", "3e4 events"), or None."""
    if isinstance(answer, bool):
        return None
    if isinstance(answer, int | float):
        return float(answer) if math.isfinite(answer) else None
    if not isinstance(answer, str):
        return None
    found = _NUMBER.search(answer.replace("\u2212", "-"))  # a typographic minus counts too
    if found is None:
        return None
    value = float(found.group().replace(",", "."))
    return value if math.isfinite(value) else None


@dataclass(frozen=True)
class NumberInBand(IAnswerChecker):
    """Type a number; right when it lies in ``[low, high]``."""

    kind: ClassVar[AnswerKind] = "number"
    low: float
    high: float
    unit: str = ""  # shown beside the box, e.g. "%"
    too_low: str = "That's lower than the data supports."
    too_high: str = "That's higher than the data supports."

    def __post_init__(self) -> None:
        if not (math.isfinite(self.low) and math.isfinite(self.high)) or self.low > self.high:
            raise ValueError("a band needs finite low <= high")

    def check(self, answer: Any, app_state: Any = None, context: Any = None) -> CheckResult:
        """Right inside the band; otherwise say which side it fell on."""
        value = parse_number(answer)
        if value is None:
            return CheckResult(False, "Type a number.")
        if value < self.low:
            return CheckResult(False, self.too_low)
        if value > self.high:
            return CheckResult(False, self.too_high)
        return CheckResult(True)


@dataclass(frozen=True)
class StateCheck(IAnswerChecker):
    """The workspace is in the right state: an ``IValidator`` judges it, as in a course."""

    kind: ClassVar[AnswerKind] = "state"
    validator: IValidator
    wrong_message: str = "Not yet. The workspace doesn't show that yet."

    def check(self, answer: Any, app_state: Any = None, context: Any = None) -> CheckResult:
        """Ask the validator; on failure, pass on its reason when it gives one."""
        if self.validator.check(app_state, context):
            return CheckResult(True)
        failure = self.validator.describe(app_state, context)
        return CheckResult(False, failure.reason if failure is not None else self.wrong_message)


@dataclass(frozen=True)
class ArtifactCheck(IAnswerChecker):
    """A file the learner exported is right. ``check_file`` reads it (path → result or bool)."""

    kind: ClassVar[AnswerKind] = "artifact"
    check_file: Callable[[Path], CheckResult | bool]
    suffixes: tuple[str, ...] = ()  # the file types the panel's picker offers, e.g. (".csv",)
    wrong_message: str = "That file doesn't show it yet."

    def check(self, answer: Any, app_state: Any = None, context: Any = None) -> CheckResult:
        """Check the picked file exists and has the right type, then read it."""
        if not answer:
            return CheckResult(False, "Pick the file you exported.")
        path = Path(answer)
        if not path.is_file():
            return CheckResult(False, "That file can't be found.")
        if self.suffixes and path.suffix.lower() not in {s.lower() for s in self.suffixes}:
            return CheckResult(False, f"Pick a {' or '.join(self.suffixes)} file.")
        result = self.check_file(path)
        if isinstance(result, CheckResult):
            return result
        return CheckResult(True) if result else CheckResult(False, self.wrong_message)


@dataclass
class ChallengeTask:
    """One question of a challenge."""

    id: str
    prompt: str
    checker: IAnswerChecker
    hints: list[str] = field(default_factory=list)  # revealed one at a time, in order
    explanation: str = ""  # shown once solved, or after giving up


@dataclass
class Challenge:
    """A scenario and the tasks that prove the learner can handle it."""

    id: str
    title: str
    brief: str
    tasks: list[ChallengeTask]
    datasets: list[str] = field(default_factory=list)  # ids in the module's Academy dataset list
    description: str = ""  # one or two lines for catalogs and the roadmap
    estimated_minutes: int = 0
    difficulty: Difficulty = "medium"
    prerequisite_ids: list[str] = field(default_factory=list)  # courses or challenges
    badge_reward: str | None = None
    reveal_after: int = 3  # wrong attempts before the explanation may be shown

    def __post_init__(self) -> None:
        if not self.id or not self.title:
            raise ValueError("a challenge needs an id and a title")
        if not self.tasks:
            raise ValueError(f"challenge {self.id} has no tasks")
        ids = [t.id for t in self.tasks]
        if len(set(ids)) != len(ids):
            raise ValueError(f"challenge {self.id} repeats a task id")
        if self.difficulty not in DIFFICULTIES:
            raise ValueError(f"challenge {self.id}: difficulty must be one of {', '.join(DIFFICULTIES)}")
        if self.reveal_after < 1:
            raise ValueError(f"challenge {self.id}: reveal_after must be at least 1")

    def task(self, task_id: str) -> ChallengeTask | None:
        """The task with that id."""
        return next((t for t in self.tasks if t.id == task_id), None)


@dataclass
class TaskRecord:
    """Where the learner stands on one task."""

    solved: bool = False
    attempts: int = 0  # wrong attempts, before it was solved
    hints: int = 0  # hints shown
    revealed: bool = False  # the explanation was shown without solving it

    def to_dict(self) -> dict[str, Any]:
        """The record as JSON."""
        return {"solved": self.solved, "attempts": self.attempts, "hints": self.hints, "revealed": self.revealed}

    @classmethod
    def from_dict(cls, data: Any) -> TaskRecord:
        """A record from JSON; anything malformed reads as a fresh task."""
        if not isinstance(data, Mapping):
            return cls()

        def whole(key: str) -> int:
            value = data.get(key)
            return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0

        return cls(data.get("solved") is True, whole("attempts"), whole("hints"), data.get("revealed") is True)


class ChallengeLog:
    """The challenges the Academy knows, and where the learner stands on each.

    Modules ``register`` their challenges at start-up, as they register courses. The learner's
    record is ``progress.json``'s ``challenges`` block; each change calls ``on_change`` (the
    Academy saves its progress there), so a caller never has to remember to save. Solving every
    task of a challenge earns its badge, kept in the same record.
    """

    def __init__(self, data: Any = None, on_change: Callable[[], None] | None = None) -> None:
        self._on_change = on_change
        self._entries: dict[str, dict[str, Any]] = {}
        self._known: dict[str, tuple[str, Challenge]] = {}  # challenge id -> (module id, challenge)
        self.load(data)

    def register(self, module_id: str, challenge: Challenge) -> None:
        """Make a module's challenge known (an id already known is replaced)."""
        self._known[challenge.id] = (module_id, challenge)

    def for_module(self, module_id: str) -> list[Challenge]:
        """A module's challenges, in the order they were registered."""
        return [c for m, c in self._known.values() if m == module_id]

    def get(self, challenge_id: str) -> Challenge | None:
        """A known challenge by id."""
        found = self._known.get(challenge_id)
        return found[1] if found else None

    def badges(self) -> list[dict[str, str]]:
        """The badges earned by solving challenges: id, label and when."""
        return [
            {"id": cid, "label": e["badge"], "earned_at": e.get("solved_at", "")}
            for cid, e in self._entries.items()
            if e.get("badge") and self.solved(cid)
        ]

    def load(self, data: Any) -> None:
        """Replace what is known with ``data`` (the saved block); malformed parts are dropped."""
        self._entries = {}
        if not isinstance(data, Mapping):
            return
        for challenge_id, entry in data.items():
            if not isinstance(challenge_id, str) or not isinstance(entry, Mapping):
                continue
            tasks = entry.get("tasks")
            records = (
                {k: TaskRecord.from_dict(v) for k, v in tasks.items() if isinstance(k, str)}
                if isinstance(tasks, Mapping)
                else {}
            )
            total = entry.get("total")
            self._entries[challenge_id] = {
                "total": total if isinstance(total, int) and not isinstance(total, bool) and total > 0 else 0,
                "tasks": records,
                **{k: v for k in ("badge", "solved_at") if isinstance(v := entry.get(k), str) and v},
            }

    def to_dict(self) -> dict[str, Any]:
        """The block to save. ``solved`` is written out so a reader needn't know the tasks."""
        return {
            challenge_id: {
                "solved": self.solved(challenge_id),
                "total": entry["total"],
                "tasks": {k: r.to_dict() for k, r in entry["tasks"].items()},
                **{k: entry[k] for k in ("badge", "solved_at") if k in entry},
            }
            for challenge_id, entry in self._entries.items()
        }

    def task(self, challenge_id: str, task_id: str) -> TaskRecord:
        """A copy of the record for one task (a fresh one if it was never tried)."""
        record = self._entries.get(challenge_id, {}).get("tasks", {}).get(task_id)
        return TaskRecord(**vars(record)) if record is not None else TaskRecord()

    def solved_tasks(self, challenge_id: str) -> set[str]:
        """The ids of the tasks solved so far."""
        tasks = self._entries.get(challenge_id, {}).get("tasks", {})
        return {k for k, r in tasks.items() if r.solved}

    def solved(self, challenge_id: str) -> bool:
        """Whether every task of the challenge is solved."""
        entry = self._entries.get(challenge_id)
        if entry is None or entry["total"] <= 0:
            return False
        return len(self.solved_tasks(challenge_id)) >= entry["total"]

    def started(self, challenge_id: str) -> bool:
        """Whether the learner has tried anything in it."""
        return challenge_id in self._entries

    def record_attempt(self, challenge: Challenge, task_id: str, ok: bool) -> TaskRecord:
        """Count an answer: solved if ``ok``, one more wrong attempt otherwise."""
        record = self._record(challenge, task_id)
        if ok:
            record.solved = True
        elif not record.solved:
            record.attempts += 1
        entry = self._entries[challenge.id]
        if self.solved(challenge.id) and "solved_at" not in entry:
            entry["solved_at"] = datetime.now(UTC).isoformat()
            if challenge.badge_reward:
                entry["badge"] = challenge.badge_reward
        self._changed()
        return TaskRecord(**vars(record))

    def record_hint(self, challenge: Challenge, task_id: str) -> int:
        """Show the next hint; returns how many hints are now shown (capped at the task's hints)."""
        task = challenge.task(task_id)
        record = self._record(challenge, task_id)
        record.hints = min(record.hints + 1, len(task.hints) if task else 0)
        self._changed()
        return record.hints

    def may_reveal(self, challenge: Challenge, task_id: str) -> bool:
        """Whether the explanation may be shown without solving (enough wrong attempts)."""
        record = self.task(challenge.id, task_id)
        return record.solved or record.revealed or record.attempts >= challenge.reveal_after

    def reveal(self, challenge: Challenge, task_id: str) -> bool:
        """Show the explanation if allowed; the task stays unsolved. Returns whether it was shown."""
        if not self.may_reveal(challenge, task_id):
            return False
        self._record(challenge, task_id).revealed = True
        self._changed()
        return True

    def reset(self, challenge_id: str) -> None:
        """Start the challenge over."""
        if self._entries.pop(challenge_id, None) is not None:
            self._changed()

    def _record(self, challenge: Challenge, task_id: str) -> TaskRecord:
        if challenge.task(task_id) is None:
            raise KeyError(f"challenge {challenge.id} has no task {task_id}")
        entry = self._entries.setdefault(challenge.id, {"total": 0, "tasks": {}})
        entry["total"] = len(challenge.tasks)
        return entry["tasks"].setdefault(task_id, TaskRecord())

    def _changed(self) -> None:
        if self._on_change is not None:
            self._on_change()


def challenge_ids(challenges: Iterable[Challenge]) -> list[str]:
    """The ids, checking none repeats (a module's challenge list)."""
    ids = [c.id for c in challenges]
    repeated = sorted({i for i in ids if ids.count(i) > 1})
    if repeated:
        raise ValueError(f"challenge ids repeat: {', '.join(repeated)}")
    return ids
