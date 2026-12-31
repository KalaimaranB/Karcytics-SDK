"""What an AI assistant is doing in a module's window, in words a person can read.

`AgentActions.watching` (agent.py) reports every step of an assistant's call — it started,
it is waiting for permission, it finished or failed — on whatever thread the call runs on.
Widgets may only be touched on the GUI thread, so this turns those reports into one Qt
signal and keeps the little that an indicator needs to know: what is happening now, what
just happened, and how many changes nobody has looked at yet.

    activity = AgentActivity(panel)
    actions.watching(activity.watch)   # safe to call from any thread
    chip.set_activity(activity)        # agent_presence.py draws it

One module has one of these, and every indicator in its window shares it, so the chip in
the top bar and the line in the footer can never disagree about what is going on.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

from .agent import ASKING, DONE, FAILED, RUNNING, AgentEvent

#: How many finished calls are kept to show someone who looked away.
RECENT_KEPT = 20

_LIVE = (ASKING, RUNNING)
_OVER = (DONE, FAILED)


@dataclass(frozen=True)
class Doing:
    """One thing the assistant is doing, or has just done, in words for a person."""

    title: str  # "Drawing gate 'CD3+'" — the action's title
    phase: str  # ASKING / RUNNING / DONE / FAILED
    changes: bool  # whether it can change the analysis
    note: str = ""  # the question while asking, the reason when failed
    seconds: float = 0.0

    @property
    def finished(self) -> bool:
        return self.phase in _OVER


class AgentActivity(QObject):
    """The assistant's activity in one module, as a signal and a few plain facts."""

    #: A `Doing`. Carried as an object because PySide6 turns `Signal(dict)` into a QVariantMap.
    moved = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._now: Doing | None = None
        self._recent: list[Doing] = []
        self._changes_since_seen = 0
        # A bound method, so PySide6 queues it onto this object's own thread when the call
        # ran on a worker's. Connected here, before any widget, so an indicator's slot always
        # reads state that has already been brought up to date.
        self.moved.connect(self._remember)

    def watch(self, event: AgentEvent) -> None:
        """Take one step of an assistant's call. Called on the thread the call runs on."""
        self.moved.emit(Doing(event.title, event.phase, event.changes, event.note, event.seconds))

    def _remember(self, doing: Doing) -> None:
        """Bring the state up to date on this object's own thread."""
        self._now = doing if doing.phase in _LIVE else None
        if doing.finished:
            self._recent.insert(0, doing)
            del self._recent[RECENT_KEPT:]
        if doing.phase == DONE and doing.changes:
            self._changes_since_seen += 1

    @property
    def now(self) -> Doing | None:
        """What the assistant is doing this moment, or None between calls."""
        return self._now

    @property
    def busy(self) -> bool:
        """A call is running or waiting now."""
        return self._now is not None

    @property
    def waiting(self) -> bool:
        """Waiting for the user to allow something."""
        return self._now is not None and self._now.phase == ASKING

    @property
    def recent(self) -> list[Doing]:
        """The finished calls, newest first."""
        return list(self._recent)

    @property
    def changes_since_seen(self) -> int:
        """Changes the assistant made that the user has not acknowledged yet.

        A failed call is not counted: nothing came of it, so there is nothing to look at.
        """
        return self._changes_since_seen

    def seen(self) -> None:
        """The user has looked at what changed; start counting again."""
        self._changes_since_seen = 0


__all__ = ["RECENT_KEPT", "AgentActivity", "Doing"]
