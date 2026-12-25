"""The Karcytics Academy state machine — dependency-injected, process-agnostic.

`AcademyManager` used to live only in the Hub (`karcytics.core.tutorial_manager`)
and reached for Hub-only globals directly: the Hub's own `event_bus`/
`KarcyticsEvent` enum and `AppConfig.APP_DATA_DIR`. That made it unusable from
an isolated plugin process, which has no access to either. This is the same
class with those two dependencies inverted into constructor arguments — see
`AcademyEventBus` below — so the Hub and any isolated plugin can each run
their own real instance, wired to whatever event bus and persistence
directory make sense for that process. Compare `PreferenceManagerProtocol`
in `preferences.py`, which inverts a Hub-only dependency the same way.

Every topic this class emits or subscribes to is a plain string, not an enum
member — the Hub's `KarcyticsEvent` enum member *names* line up with these
strings exactly (`"ACADEMY_STEP_CHANGED"`, `"PROJECT_LOADED"`, etc.), so a
Hub-side `AcademyEventBus` implementation can do `KarcyticsEvent[topic]` to
bridge into the real enum-keyed bus. A plugin-side implementation can use the
string directly as its topic key.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .challenges import ChallengeLog
from .io import load_json, save_json
from .tutorial_models import (
    QUESTION_CHECK,
    BaseStep,
    Course,
    ForcedInteractionStep,
    QuestionStep,
    WaitForEventStep,
)

logger = logging.getLogger(__name__)

# `{answer:<question_id>}` in a step's text → the learner's recorded answer.
_ANSWER_PLACEHOLDER = re.compile(r"\{answer:([A-Za-z0-9_.-]+)\}")

# Canonical topic names. These match the Hub's `KarcyticsEvent` enum member
# names exactly (see `karcytics.core.event_bus`) so a Hub-side event bus
# adapter can resolve them with a plain `KarcyticsEvent[topic]` lookup.
ACADEMY_STEP_CHANGED = "ACADEMY_STEP_CHANGED"
ACADEMY_COURSE_COMPLETED = "ACADEMY_COURSE_COMPLETED"
ACADEMY_SUBTASK_COMPLETED = "ACADEMY_SUBTASK_COMPLETED"
ACADEMY_CHECKPOINT_SAVED = "ACADEMY_CHECKPOINT_SAVED"
ACADEMY_COURSE_PREPARE_PROJECT = "ACADEMY_COURSE_PREPARE_PROJECT"

# Emitted with (course_id, snapshot) when the live course is paused, and with
# (course_id, step) when a paused one resumes. Plugin-process only: the Hub
# never runs a pausable course, so these have no KarcyticsEvent counterpart.
ACADEMY_COURSE_PAUSED = "ACADEMY_COURSE_PAUSED"
ACADEMY_COURSE_RESUMED = "ACADEMY_COURSE_RESUMED"

# Emitted with (step, is_reviewing) whenever the *reviewed* step changes.
# Deliberately separate from ACADEMY_STEP_CHANGED (which means "the live
# course actually progressed") so existing/future subscribers can't mistake
# read-only review navigation for real progress by forgetting to check a
# flag. Not yet mirrored in the Hub's KarcyticsEvent enum — see
# AcademyEventBus docs above; a Hub-side adapter for this topic is a
# separate follow-up if review mode ships for Hub-native courses.
ACADEMY_REVIEW_STATE_CHANGED = "ACADEMY_REVIEW_STATE_CHANGED"


@runtime_checkable
class AcademyEventBus(Protocol):
    """What `AcademyManager` needs from a process's event bus.

    `emit` takes the same variable positional args the Hub's real
    `EventManager.emit()` always has (a step object, a `(course_id,
    badge_reward)` pair, and so on) — an implementation wrapping a
    single-payload bus (like a plugin's `CentralEventBus`) packs/unpacks
    that itself.
    """

    def subscribe(self, topic: str, callback: Callable[..., Any]) -> None: ...

    def unsubscribe(self, topic: str, callback: Callable[..., Any]) -> None: ...

    def emit(self, topic: str, *args: Any) -> None: ...


class AcademyManager:
    """Manages the Karcytics Academy state machine and module courses.

    Identical state machine to the Hub's original `AcademyManager`; only the
    event bus and the persistence directory are now supplied by the caller
    instead of imported directly.
    """

    def __init__(self, event_bus: AcademyEventBus, persistence_dir: Path) -> None:
        """Initialize academy paths, course registries, progress data, and active course state."""
        self._event_bus = event_bus
        self.config_dir = persistence_dir
        self.progress_file = self.config_dir / "progress.json"
        self.checkpoints_dir = self.config_dir / "checkpoints"

        # Maps module_id to a list of registered courses
        self.courses_by_module: dict[str, list[Course]] = {}

        # Persistence data
        self.completed_courses: list[str] = []
        self.badges: list[dict[str, Any]] = []
        self.prerequisites_met: dict[str, str] = {}  # course_id -> workflow_hash
        # course_id -> question_id -> {"choices": [...], "attempts": n, "correct": bool}. Local only
        # (progress.json); lets a later step — even in a later course — reveal a prediction the learner made.
        self.answers: dict[str, dict[str, dict[str, Any]]] = {}
        # course_id -> the latest unfinished attempt at it (see record_in_progress): where it was saved and
        # how far it got. Feeds the catalog's progress; the attempt itself lives in its workflow.
        self.in_progress: dict[str, dict[str, Any]] = {}
        # Challenges: solved tasks, wrong attempts and hints, per challenge. Saves itself.
        self.challenges = ChallengeLog(on_change=self._save_progress)
        # Whether TutorialOverlay draws the Cyto character during courses — the learner's own choice (a
        # checkbox in AcademyCatalogWindow). The bubble and spotlights show either way.
        self.show_character = True
        # Whether the live QuestionStep has been answered (correctly, for a
        # "check" question); next_step() won't leave it otherwise.
        self._question_answered = False

        # State tracking
        self.active_course: Course | None = None
        self.current_step: BaseStep | None = None
        self.active_subtask_progress: dict[str, bool] = {}

        # Read-only "review" navigation (back/forward through already-visited steps). step_history records
        # the actual path taken through the live course, in visitation order; _review_index points into it
        # while reviewing, or is None while live. Session-only, cleared whenever a course (re)starts or resets.
        self.step_history: list[str] = []
        self._review_index: int | None = None

        # Tracks the active event subscription for WaitForEventStep
        self._wait_event_subscription: tuple[str, Callable[..., Any]] | None = None

        self._load_progress()

    def _load_progress(self) -> None:
        """Loads progress from disk."""
        if not self.progress_file.exists():
            return
        try:
            data = load_json(str(self.progress_file))
        except Exception as e:
            logger.warning(f"Failed to load academy progress: {e}")
            return
        self.completed_courses = data.get("completed_courses", [])
        self.badges = data.get("badges", [])
        self.prerequisites_met = data.get("prerequisites_met", {})
        self.answers = data.get("answers", {})
        self.in_progress = data.get("in_progress", {})
        self.challenges.load(data.get("challenges"))
        self.show_character = bool(data.get("show_character", True))

    def _save_progress(self) -> None:
        """Saves current progress to disk."""
        data = {
            "completed_courses": self.completed_courses,
            "badges": self.badges,
            "prerequisites_met": self.prerequisites_met,
            "answers": self.answers,
            "in_progress": self.in_progress,
            "challenges": self.challenges.to_dict(),
            "show_character": self.show_character,
        }
        try:
            save_json(str(self.progress_file), data)
        except Exception as e:
            logger.error(f"Failed to save academy progress: {e}")

    def set_show_character(self, show: bool) -> None:
        """Turns the Cyto character on or off for this plugin's courses, persistently."""
        self.show_character = bool(show)
        self._save_progress()

    def register_storyboard(self, module_id: str, course: Course) -> None:
        """Registers a new tutorial course for a specific module."""
        if module_id not in self.courses_by_module:
            self.courses_by_module[module_id] = []
        self.courses_by_module[module_id].append(course)
        logger.info(f"Registered Academy course '{course.title}' for module '{module_id}'")

    def get_courses_for_module(self, module_id: str) -> list[Course]:
        """Returns all registered courses for the given module ID."""
        return self.courses_by_module.get(module_id, [])

    def start_course(self, course_id: str) -> None:
        """Requests to start a course. The UI/Plugin must handle project setup and call confirmed."""
        self._event_bus.emit(ACADEMY_COURSE_PREPARE_PROJECT, course_id)

    def start_course_confirmed(self, course_id: str) -> bool:
        """Start a prepared course and activate its initial step.

        Parameters:
            course_id (str): Identifier of the course to start.

        Returns:
            bool: `true` if the course was found and started, `false` otherwise.
        """
        for courses in self.courses_by_module.values():
            for course in courses:
                if course.id == course_id:
                    self.active_course = course
                    self.step_history = []
                    self._review_index = None

                    if course.steps:
                        self.current_step = course.steps[0]
                        self._question_answered = False
                        self.active_subtask_progress = {}
                        # Subscribe immediately if the first step is a WaitForEventStep
                        if isinstance(self.current_step, WaitForEventStep):
                            self._subscribe_wait_event(self.current_step)

                    self._emit_step_changed()
                    return True
        logger.error(f"Attempted to start unknown course: {course_id}")
        return False

    def record_prerequisite(self, course_id: str, workflow_hash: str) -> None:
        """Records that a course prerequisite workflow was saved."""
        self.prerequisites_met[course_id] = workflow_hash
        self._save_progress()

    def has_prerequisite(self, course_id: str) -> bool:
        """Checks if a course has its prerequisite workflow hash recorded."""
        return course_id in self.prerequisites_met

    def next_step(self, specific_step_id: str | None = None, _internal_force: bool = False) -> None:
        """Progresses the state machine to the next step."""
        if not self.active_course or not self.current_step:
            return

        if self.is_reviewing:
            logger.warning("Cannot advance: currently reviewing a past step.")
            return

        # Enforce sub-task completion if it's a ForcedInteractionStep
        if isinstance(self.current_step, ForcedInteractionStep) and specific_step_id is None:
            progress = self._get_current_subtask_progress()
            if not all(progress.get(task.id, False) for task in self.current_step.sub_tasks):
                logger.warning("Cannot advance: not all sub-tasks completed.")
                return

        if isinstance(self.current_step, QuestionStep) and not self._question_answered:
            logger.warning("Cannot advance: question not answered yet.")
            return

        if isinstance(self.current_step, WaitForEventStep) and not _internal_force and specific_step_id is None:
            logger.warning(f"Cannot advance: waiting for event {self.current_step.event_name}")
            return

        # Unsubscribe any previous WaitForEventStep listener before moving on
        self._cancel_wait_subscription()

        next_id = specific_step_id or self.current_step.next_step_id
        self._advance_to(next_id)

    def _advance_to(self, next_id: str | None) -> None:
        """Resolves `next_id` per its three special forms — a real step id,
        `"__abandon__"`, or falsy/`"__complete__"` — and applies it. Split
        out of `next_step()` to keep that method's own branching (the
        guard clauses above) under the complexity limit.
        """
        if next_id == "__abandon__":
            self.abandon_course()
            return

        self._question_answered = False
        if next_id and next_id != "__complete__":
            self.current_step = self.active_course.get_step(next_id) if self.active_course else None
            if self.current_step:
                # Reset subtask progress for the new step
                if isinstance(self.current_step, ForcedInteractionStep):
                    self.active_subtask_progress = {}
                # Subscribe if this is a WaitForEventStep
                if isinstance(self.current_step, WaitForEventStep):
                    self._subscribe_wait_event(self.current_step)
            self._emit_step_changed()
        else:
            self.complete_course()
            self.current_step = None
            self._emit_step_changed()

    # ── Questions ──────────────────────────────────────────────────────────

    def record_answer(self, selected: list[int], attempts: int) -> bool:
        """Records the learner's answer to the live `QuestionStep`.

        Returns whether it answers the question (any selection answers a
        prediction). Only a correct answer unlocks `next_step()`; every
        answer is saved, so attempts count how many tries it took.
        """
        step = self.current_step
        if not self.active_course or not isinstance(step, QuestionStep) or self.is_reviewing:
            return False
        correct = step.is_correct(set(selected))
        if correct:
            self._question_answered = True
        if step.question_id:
            self.answers.setdefault(self.active_course.id, {})[step.question_id] = {
                "choices": [step.choices[i].text for i in sorted(selected)],
                "attempts": attempts,
                "correct": correct if step.kind == QUESTION_CHECK else None,
            }
            self._save_progress()
        return correct

    def recorded_answer(self, question_id: str) -> str | None:
        """The learner's recorded answer to `question_id`, from any course."""
        for per_course in self.answers.values():
            entry = per_course.get(question_id)
            if entry and entry.get("choices"):
                return " / ".join(entry["choices"])
        return None

    def format_step_text(self, text: str) -> str:
        """Replaces each `{answer:<question_id>}` with the recorded answer.

        An unanswered placeholder becomes "(not answered)" rather than
        leaking the raw placeholder into the bubble.
        """
        return _ANSWER_PLACEHOLDER.sub(lambda m: self.recorded_answer(m.group(1)) or "(not answered)", text)

    def complete_subtask(self, subtask_id: str) -> None:
        """Marks a sub-task as complete for the current step."""
        if not self.active_course or not isinstance(self.current_step, ForcedInteractionStep):
            return
        if self.is_reviewing:
            return

        valid_ids = [t.id for t in self.current_step.sub_tasks]
        if subtask_id not in valid_ids:
            return

        self.active_subtask_progress[subtask_id] = True

        remaining = sum(1 for t in valid_ids if not self.active_subtask_progress.get(t, False))
        self._event_bus.emit(ACADEMY_SUBTASK_COMPLETED, subtask_id, remaining)

    def _get_current_subtask_progress(self) -> dict[str, bool]:
        if not self.active_course:
            return {}
        return self.active_subtask_progress

    def _subscribe_wait_event(self, step: WaitForEventStep) -> None:
        """Subscribe to the named event so the step auto-advances when it fires."""
        if not step.event_name:
            logger.error(f"WaitForEventStep {step.id!r} has no event_name set")
            return

        topic = step.event_name
        step_id = step.id

        def _on_event(*_args: Any, **_kwargs: Any) -> Any:
            # Only advance if we're still on this step
            if self.current_step and self.current_step.id == step_id:
                self.next_step(_internal_force=True)

        self._event_bus.subscribe(topic, _on_event)
        self._wait_event_subscription = (topic, _on_event)
        logger.debug(f"WaitForEventStep {step_id!r}: subscribed to {topic}")

    def _cancel_wait_subscription(self) -> None:
        """Unsubscribe any active WaitForEventStep listener."""
        if self._wait_event_subscription:
            topic, callback = self._wait_event_subscription
            self._event_bus.unsubscribe(topic, callback)
            self._wait_event_subscription = None

    def complete_course(self) -> None:
        """Marks the active course as completed and awards badges."""
        if self.is_reviewing:
            return
        self._cancel_wait_subscription()
        if self.active_course:
            course_id = self.active_course.id
            if course_id not in self.completed_courses:
                self.completed_courses.append(course_id)

            if self.active_course.badge_reward:
                self._award_badge(self.active_course)

            self._save_checkpoint(course_id)
            # The finished attempt is now the latest one, so the catalog
            # shows "completed" rather than an older paused attempt.
            self.in_progress.pop(course_id, None)
            self._save_progress()

            self._event_bus.emit(ACADEMY_COURSE_COMPLETED, course_id, self.active_course.badge_reward)

    def abandon_course(self) -> None:
        """Leaves the active course without marking it complete or awarding
        a badge — the `next_step_id="__abandon__"` counterpart to
        `complete_course()`'s `"__complete__"`/`None` sentinel, for a step
        that has nowhere useful to send the user (e.g. a "you haven't
        finished the prerequisite course yet" screen). Progress is not
        saved, matching `build_academy_overlay`'s close-button handler
        (`_on_skip`) in `academy_driver.py`, which this mirrors exactly —
        so relaunching the course later starts over from the beginning.
        """
        if self.is_reviewing:
            return
        self._cancel_wait_subscription()
        self.active_course = None
        self.current_step = None
        self._emit_step_changed()

    def reset_course(self, course_id: str) -> None:
        """Clears progress for a specific course, allowing the user to start over."""
        modified = False
        if course_id in self.completed_courses:
            self.completed_courses.remove(course_id)
            modified = True

        initial_len = len(self.badges)
        self.badges = [b for b in self.badges if b.get("id") != course_id]
        if len(self.badges) != initial_len:
            modified = True

        if modified:
            self._save_progress()
            logger.info(f"Progress reset for course {course_id}")

            # Reset state
            self.active_course = None
            self.current_step = None
            self.step_history = []
            self._review_index = None
            self._emit_step_changed()

    # ── Pause and resume ───────────────────────────────────────────────────

    def find_course(self, course_id: str) -> Course | None:
        """The registered course with this id, from any module."""
        for courses in self.courses_by_module.values():
            for course in courses:
                if course.id == course_id:
                    return course
        return None

    def step_position(self, course: Course | None = None, step_id: str | None = None) -> tuple[int, int]:
        """`(step_number, step_total)` along the course's main path.

        Defaults to the live course and step. A step off the main path (a
        retry or side branch) counts as the last main-path step visited
        before it — the same number the overlay's progress bar shows.
        """
        course = course or self.active_course
        if course is None:
            return 0, 0
        main_path = course.get_main_path()
        if step_id is None:
            step_id = self.current_step.id if self.current_step else None
        if step_id in main_path:
            return main_path.index(step_id) + 1, len(main_path)
        for visited in reversed(self.step_history):
            if visited in main_path:
                return main_path.index(visited) + 1, len(main_path)
        return (1 if step_id else 0), len(main_path)

    def session_snapshot(self) -> dict[str, Any] | None:
        """Everything needed to resume the live course later, as plain JSON.

        None when no course is running. The caller stores it (a plugin keeps
        it in the course's workflow) and hands it back to `restore_session()`.
        """
        if not self.active_course or not self.current_step:
            return None
        step_number, step_total = self.step_position()
        return {
            "course_id": self.active_course.id,
            "course_title": self.active_course.title,
            "step_id": self.current_step.id,
            "step_history": list(self.step_history),
            "subtask_progress": dict(self.active_subtask_progress),
            "step_number": step_number,
            "step_total": step_total,
            "updated_at": datetime.now(UTC).isoformat(),
        }

    def pause(self) -> dict[str, Any] | None:
        """Stops the live course and returns its snapshot (None if none is running).

        Leaves review mode first, so the snapshot is the live step. The
        course is no longer active afterwards: the overlay hides and
        nothing advances until `restore_session()`.
        """
        if self.is_reviewing:
            self.return_to_current()
        snapshot = self.session_snapshot()
        if snapshot is None:
            return None
        self._cancel_wait_subscription()
        self.active_course = None
        self.current_step = None
        self._question_answered = False
        self._event_bus.emit(ACADEMY_COURSE_PAUSED, snapshot["course_id"], snapshot)
        self._event_bus.emit(ACADEMY_STEP_CHANGED, None)
        return snapshot

    def restore_session(self, snapshot: dict[str, Any]) -> bool:
        """Resumes a course from a `session_snapshot()`.

        Lands on the saved step, or on its `resume_step_id` when it has one
        (the history is cut back to that step, and sub-task progress — which
        belonged to the step left behind — is dropped). An unknown step id
        restarts the course. Returns False for an unknown course.
        """
        course = self.find_course(snapshot.get("course_id", ""))
        if course is None or not course.steps:
            logger.error(f"Cannot resume unknown course: {snapshot.get('course_id')!r}")
            return False

        self._cancel_wait_subscription()
        history = [s for s in snapshot.get("step_history", []) if course.get_step(s)]
        subtasks = dict(snapshot.get("subtask_progress", {}))
        step = course.get_step(snapshot.get("step_id", ""))
        if step is not None and step.resume_step_id and course.get_step(step.resume_step_id):
            step = course.get_step(step.resume_step_id)
            subtasks = {}
            if step is not None and step.id in history:
                history = history[: len(history) - history[::-1].index(step.id)]
        if step is None:
            step, history, subtasks = course.steps[0], [], {}

        self.active_course = course
        self.current_step = step
        self.step_history = history
        self._review_index = None
        self._question_answered = False
        self.active_subtask_progress = subtasks if isinstance(step, ForcedInteractionStep) else {}
        if isinstance(step, WaitForEventStep):
            self._subscribe_wait_event(step)
        self._event_bus.emit(ACADEMY_COURSE_RESUMED, course.id, step)
        self._emit_step_changed()
        return True

    def record_in_progress(self, course_id: str, entry: dict[str, Any]) -> None:
        """Stores the latest unfinished attempt at `course_id` for the catalog.

        `entry` is whatever the plugin wants to find it by again (workflow
        filename, project dir) plus `step_number`/`step_total`. A newer
        attempt replaces an older one.
        """
        self.in_progress[course_id] = {**entry, "updated_at": datetime.now(UTC).isoformat()}
        self._save_progress()

    def forget_in_progress(self, course_id: str, **match: Any) -> None:
        """Drops the attempt at `course_id` — only if every `match` key equals
        the attempt's (e.g. `workflow="a.json"`), so leaving one attempt
        never forgets a newer one saved elsewhere.
        """
        attempt = self.in_progress.get(course_id)
        if attempt is None or any(attempt.get(key) != value for key, value in match.items()):
            return
        del self.in_progress[course_id]
        self._save_progress()

    def get_in_progress(self, course_id: str) -> dict[str, Any] | None:
        """The latest unfinished attempt at `course_id`, if any."""
        return self.in_progress.get(course_id)

    def _award_badge(self, course: Course) -> None:
        """Awards a badge if not already earned."""
        if not any(b["id"] == course.id for b in self.badges):
            badge = {
                "id": course.id,
                "label": course.badge_reward,
                "icon": course.badge_icon,
                "earned_at": datetime.now(UTC).isoformat(),
            }
            self.badges.append(badge)
            logger.info(f"Awarded badge: {course.badge_reward}")

    def _save_checkpoint(self, course_id: str) -> None:
        """Saves the current workflow state as a checkpoint."""
        checkpoint_path = self.checkpoints_dir / f"{course_id}.json"
        # In a real app, we would call the workflow_manager.serialize_state() here.
        # For now we create a dummy file. Carried forward as-is from the Hub's
        # original implementation — a pre-existing stub, not a new gap.
        data = {"checkpoint_for": course_id, "timestamp": datetime.now(UTC).isoformat()}
        try:
            save_json(str(checkpoint_path), data)
        except Exception as e:
            logger.error(f"Failed to save checkpoint for {course_id}: {e}")
            return
        self._event_bus.emit(ACADEMY_CHECKPOINT_SAVED, course_id, str(checkpoint_path))

    def restore_checkpoint(self, course_id: str) -> bool:
        """Restores the workflow state from a checkpoint."""
        checkpoint_path = self.checkpoints_dir / f"{course_id}.json"
        if not checkpoint_path.exists():
            logger.error(f"Checkpoint for {course_id} not found.")
            return False

        # Real app: call workflow_manager.load_state(checkpoint_path)
        logger.info(f"Restored checkpoint for {course_id}")
        return True

    def verify_state(self, validator_obj: Any, app_state: Any, context: Any = None) -> tuple[bool, str]:
        """Runs an IValidator against the app state (and the panel's academy context)."""
        try:
            is_valid = validator_obj.check(app_state, context)
            return is_valid, "Validation passed" if is_valid else "Validation failed"
        except Exception as e:
            logger.error(f"Validator exception: {e}")
            return False, f"Error running validation: {e}"

    def _emit_step_changed(self) -> None:
        """Notifies the UI overlay that the tutorial state has progressed."""
        if self.current_step is not None and (not self.step_history or self.step_history[-1] != self.current_step.id):
            self.step_history.append(self.current_step.id)
        self._event_bus.emit(ACADEMY_STEP_CHANGED, self.current_step)

    @property
    def is_reviewing(self) -> bool:
        """True while a past step is being displayed read-only (see review_previous)."""
        return self._review_index is not None

    def can_review_previous(self) -> bool:
        """True if there is an earlier visited step to review."""
        if not self.step_history:
            return False
        anchor = self._review_index if self._review_index is not None else len(self.step_history) - 1
        return anchor > 0

    def can_review_next(self) -> bool:
        """True if currently reviewing and there is a later visited step to page to."""
        if self._review_index is None:
            return False
        return self._review_index < len(self.step_history) - 1

    def get_review_step(self) -> BaseStep | None:
        """Returns the step currently being reviewed, or None if not reviewing."""
        if self._review_index is None or not self.active_course:
            return None
        return self.active_course.get_step(self.step_history[self._review_index])

    def review_previous(self) -> bool:
        """Moves the review pointer one step further back in visitation history.

        The first call while live starts reviewing from the entry just
        before the current step. Never touches `current_step` or any
        progress state — only what should be *displayed* changes.
        """
        if not self.can_review_previous():
            return False
        anchor = self._review_index if self._review_index is not None else len(self.step_history) - 1
        self._review_index = anchor - 1
        self._event_bus.emit(ACADEMY_REVIEW_STATE_CHANGED, self.get_review_step(), True)
        return True

    def review_next(self) -> bool:
        """Moves the review pointer one step forward.

        Lets the user page back and forth within already-visited history
        (back 5, forward 2, back 3, ...) without leaving review mode. Landing
        back on the live step itself — the last `step_history` entry — exits
        review mode outright via `return_to_current()` instead of merely
        displaying it read-only: paging all the way forward should mean
        "I'm back," not "I'm reviewing a read-only copy of where I already
        am." Previously this only capped the pointer there, so walking
        forward back to the current step left `is_reviewing` stuck True —
        the overlay kept showing the review lock/banner and disabling
        `btn_next` (see TutorialOverlay._render_review_step) even though the
        user was, from their perspective, already "back."
        """
        if not self.can_review_next():
            return False
        assert self._review_index is not None
        self._review_index += 1
        if self._review_index == len(self.step_history) - 1:
            self.return_to_current()
        else:
            self._event_bus.emit(ACADEMY_REVIEW_STATE_CHANGED, self.get_review_step(), True)
        return True

    def return_to_current(self) -> None:
        """Exits review mode and restores the live step's full interactivity."""
        if self._review_index is None:
            return
        self._review_index = None
        self._event_bus.emit(ACADEMY_REVIEW_STATE_CHANGED, self.current_step, False)

    def get_progress(self, course_id: str) -> float:
        """Returns completion percentage: 100.0 once completed, else how far
        the latest unfinished attempt got (0.0 if none).

        A completed course reads 100 even with a newer attempt in progress.
        """
        if course_id in self.completed_courses or any(b.get("id") == course_id for b in self.badges):
            if course_id not in self.completed_courses:
                self.completed_courses.append(course_id)
                self._save_progress()
            return 100.0

        attempt = self.in_progress.get(course_id)
        if attempt and attempt.get("step_total"):
            # Never 100 for an unfinished attempt, even on its last step.
            return min(99.0, 100.0 * attempt.get("step_number", 0) / attempt["step_total"])
        return 0.0

    def is_core_intro_done(self) -> bool:
        """Returns True if the core onboarding tour has been completed."""
        return "core_intro_v1" in self.completed_courses
