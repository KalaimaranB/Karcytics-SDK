"""Checking a step the learner is working on, and how soon to look again.

`AcademyStepDriver` judges a `VerificationStep` every couple of seconds: it
moves the course on, or says what's wrong. That is the right pace for hints
and far too slow for a right answer, so between those looks `QuickCheck` asks
only "is it done yet?" and never reports a failure.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from .tutorial_models import IValidator, ValidationFailure

logger = logging.getLogger(__name__)

_CHECK_EVERY_TICKS = 2
#: A check waits at least this many times as long as the last one took, so a
#: slow validator (or a slow computer) spends little of its time on checking.
_REST_FACTOR = 20


def passes(validator: IValidator | None, app_state: Any, context: Any) -> bool:
    """Whether the step is done; one without a validator, or whose validator breaks, isn't."""
    try:
        return validator is not None and validator.check(app_state, context)
    except Exception as e:
        logger.exception(f"Academy: VerificationStep validation error: {e}")
        return False


def describe_failure(validator: IValidator | None, app_state: Any, context: Any) -> ValidationFailure | None:
    """What the validator says is wrong, if it can tell."""
    try:
        return validator.describe(app_state, context) if validator is not None else None
    except Exception as e:
        logger.exception(f"Academy: describe_failure error: {e}")
        return None


class QuickCheck:
    """Decides, tick by tick, whether the current step has just been completed."""

    def __init__(self, tick_ms: int) -> None:
        self._tick_ms = tick_ms
        self.reset()

    def reset(self) -> None:
        """A new step is showing."""
        self._wait = 0  # the first tick checks
        self._first = True
        self._done_on_arrival = False

    def completed(self, passes: Callable[[], bool]) -> bool:
        """Call once per tick: True if `passes()` was checked now and the step is done.

        A step that is already done as it appears is left to the regular look,
        so its text stays up long enough to read. Nothing is checked while a
        mouse button is down: a drag that passes through the right answer
        isn't finished.
        """
        if self._done_on_arrival or QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            return False
        if self._wait > 0:
            self._wait -= 1
            return False

        started = time.perf_counter()
        passed = passes()
        took_ms = (time.perf_counter() - started) * 1000
        self._wait = max(_CHECK_EVERY_TICKS, math.ceil(took_ms * _REST_FACTOR / self._tick_ms)) - 1

        self._done_on_arrival = passed and self._first
        self._first = False
        return passed and not self._done_on_arrival
