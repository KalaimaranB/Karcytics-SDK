"""A learner's Academy progress in one module, as the module's ``progress.json`` records it.

``AcademyManager`` (karcytics_sdk.plugin) writes the file; the Hub reads it with ``read_progress``
without starting the module, and ``roadmaps.evaluate`` turns it into each station's state. Nothing
here imports Qt.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MAX_PROGRESS_BYTES = 5_000_000


def academy_dir(module_id: str) -> Path:
    """The folder a module's Academy keeps its progress in."""
    return Path.home() / ".karcytics" / "plugin_configs" / module_id / "academy"


def progress_path(module_id: str) -> Path:
    """A module's Academy progress file (written by ``AcademyManager``)."""
    return academy_dir(module_id) / "progress.json"


@dataclass(frozen=True)
class Progress:
    """What a learner has done in one module's Academy."""

    completed: frozenset[str] = frozenset()
    fractions: Mapping[str, float] = field(default_factory=dict)  # unfinished attempts, 0–1

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Progress:
        """Read ``AcademyManager``'s progress data. Unknown or malformed parts are skipped."""
        done: set[str] = {c for c in data.get("completed_courses", []) or [] if isinstance(c, str)}
        done |= {b["id"] for b in data.get("badges", []) or [] if isinstance(b, dict) and isinstance(b.get("id"), str)}
        challenges = data.get("challenges", {})
        if isinstance(challenges, dict):
            done |= {k for k, v in challenges.items() if isinstance(v, dict) and v.get("solved") is True}
        fractions: dict[str, float] = {}
        in_progress = data.get("in_progress", {})
        if isinstance(in_progress, dict):
            for course_id, attempt in in_progress.items():
                fraction = _attempt_fraction(attempt)
                if fraction is not None and course_id not in done:
                    fractions[course_id] = fraction
        if isinstance(challenges, dict):
            for challenge_id, entry in challenges.items():
                fraction = _challenge_fraction(entry)
                if fraction is not None and challenge_id not in done:
                    fractions[challenge_id] = fraction
        return cls(frozenset(done), fractions)


def _challenge_fraction(entry: Any) -> float | None:
    """How far an unsolved challenge got: solved tasks over its tasks, or None if none solved."""
    if not isinstance(entry, Mapping):
        return None
    total, tasks = entry.get("total"), entry.get("tasks")
    if not isinstance(total, int) or isinstance(total, bool) or total <= 0 or not isinstance(tasks, Mapping):
        return None
    solved = sum(1 for t in tasks.values() if isinstance(t, Mapping) and t.get("solved") is True)
    return min(solved / total, 0.99) if solved else None


def read_progress(path: Path) -> Progress:
    """A module's Academy progress, or no progress if the file is missing or unreadable."""
    try:
        if path.stat().st_size > MAX_PROGRESS_BYTES:
            return Progress()
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return Progress()
    return Progress.from_dict(data) if isinstance(data, dict) else Progress()


def _attempt_fraction(attempt: Any) -> float | None:
    if not isinstance(attempt, dict):
        return None
    number, total = attempt.get("step_number"), attempt.get("step_total")
    if not isinstance(number, int | float) or not isinstance(total, int | float) or total <= 0:
        return None
    return max(0.0, min(0.99, float(number) / float(total)))  # never "done" while unfinished
