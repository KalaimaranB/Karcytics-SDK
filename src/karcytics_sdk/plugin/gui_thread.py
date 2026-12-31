"""Keeps a module's window answering: garbage is collected on its thread only, and every freeze
is logged with what held it, and busy workers hand over to it quickly.
``run_answering`` runs a module's event loop with all three.
"""

from __future__ import annotations

import gc
import sys
import threading
import time
import traceback
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QCoreApplication, QObject, Qt, QTimer

from .logging import get_logger

logger = get_logger(__name__)

STALL_MS = 250  # a freeze people notice: logged
_BEAT_MS = 25
_FRAMES_KEPT = 8
# Python's default is 5 ms: with workers busy, each small step of painting the window can wait
# that long for its turn, and a repaint is hundreds of them.
_TURN_SECONDS = 0.0005


def take_short_turns() -> None:
    """Have Python threads hand over often, so busy workers don't hold up the window."""
    sys.setswitchinterval(_TURN_SECONDS)


class GuiThreadGC(QObject):
    """Runs Python's cyclic garbage collection on the GUI thread, never on a worker.

    Python collects on whichever thread happens to allocate. When a worker thread did, and the
    garbage held a widget or a running ``QTimer``, Qt objects were destroyed off their own thread
    ("Timers cannot be stopped from another thread") and the next timer event crashed the process.
    Automatic collection is switched off and the same thresholds are checked here instead.
    """

    INTERVAL_MS = 500

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._thresholds = gc.get_threshold()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.check)

    def start(self) -> None:
        """Take over from Python's own collection (call on the GUI thread)."""
        gc.disable()
        self._timer.start(self.INTERVAL_MS)

    def stop(self) -> None:
        """Give collection back to Python."""
        self._timer.stop()
        gc.enable()

    def check(self) -> int:
        """Collect the oldest generation that is due; which one (-1: none)."""
        # get_count counts allocations for generation 0 and younger collections for 1 and 2.
        # Without automatic collection those two only move here, once per check.
        counts = gc.get_count()
        if counts[0] <= self._thresholds[0]:
            return -1
        due = 2 if counts[2] > self._thresholds[2] else 1 if counts[1] > self._thresholds[1] else 0
        gc.collect(due)
        return due


class StallWatch(QObject):
    """Notices whenever the GUI thread stops answering, and what it was doing.

    A timer beats on the GUI thread; a daemon thread watches the beat. Once it is late the
    watcher samples the GUI thread's Python stack until it comes back, so a freeze is reported
    with the lines that held it (`stalled`: milliseconds and stacks, most seen first).
    """

    def __init__(
        self,
        stalled: Callable[[float, list[tuple[str, int]]], None] | None = None,
        limit_ms: float = STALL_MS,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._stalled = stalled or _log_stall
        self._limit_ms = limit_ms
        self._gui_ident = threading.get_ident()
        self._last = time.perf_counter()
        self._seen: Counter[str] = Counter()
        self._stop = threading.Event()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._beat)

    def start(self) -> None:
        """Begin watching (call on the GUI thread)."""
        self._last = time.perf_counter()
        self._timer.start(_BEAT_MS)
        threading.Thread(target=self._watch, name="karcytics-stall-watch", daemon=True).start()

    def stop(self) -> None:
        """Stop watching."""
        self._timer.stop()
        self._stop.set()

    def _beat(self) -> None:
        now = time.perf_counter()
        late_ms = (now - self._last) * 1000
        self._last = now
        if late_ms > self._limit_ms:
            self._stalled(late_ms, self._seen.most_common(3))
        if self._seen:
            self._seen = Counter()

    def _watch(self) -> None:
        # Asleep except for one look per beat; it samples only while the beat is late.
        while not self._stop.wait(_BEAT_MS / 1000):
            if (time.perf_counter() - self._last) * 1000 > self._limit_ms / 3:
                self._seen[_stack_of(self._gui_ident)] += 1


def _stack_of(ident: int) -> str:
    """The thread's innermost calls, innermost first, libraries left out where there is own code."""
    frames: Any = sys._current_frames().get(ident)
    if frames is None:
        return "?"
    # Line numbers only: reading source text here would touch the disk during a freeze.
    calls = [(f.f_code.co_filename, line, f.f_code.co_name) for f, line in traceback.walk_stack(frames)]
    own = [c for c in calls if "site-packages" not in c[0] and "/lib/python" not in c[0]] or calls
    return " < ".join(f"{Path(name).name}:{line} {func}" for name, line, func in own[:_FRAMES_KEPT])


def _log_stall(ms: float, stacks: list[tuple[str, int]]) -> None:
    held = "; ".join(f"{count}x {stack}" for stack, count in stacks) or "nothing sampled"
    logger.warning("The window did not answer for %.0f ms. Held by: %s", ms, held)


def run_answering(app: QCoreApplication) -> int:
    """Run the module's event loop with its window kept answering; the exit code."""
    take_short_turns()
    garbage, stalls = GuiThreadGC(app), StallWatch(parent=app)
    garbage.start()
    stalls.start()
    try:
        return app.exec()
    finally:
        stalls.stop()
