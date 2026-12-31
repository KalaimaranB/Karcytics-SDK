"""What an assistant's call is doing, moment by moment, for a module that shows it.

This lives apart from `agent.py` only because that file is as long as it may get; the one
place it is raised is `AgentActions._tell`, and `agent_activity.py` turns it into something a
window can draw. Qt-free, since the call it describes may be running on any thread.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: What an assistant's call is doing, for a module that shows it (`AgentActions.watching`).
ASKING = "asking"  # waiting for the user to allow it
RUNNING = "running"
DONE = "done"
FAILED = "failed"


@dataclass(frozen=True)
class AgentEvent:
    """One moment in an assistant's call, for a module that shows what is happening.

    A module cannot see this for itself: the wait for permission and a call refused before the
    handler runs both happen here, not in the handler. Transparency is part of the contract —
    a user must be able to watch an assistant work — so the hook belongs with the protocol.
    """

    action: str  # the action's name, as the assistant called it
    title: str  # what to show a person: the action's title, else its name
    kind: str
    phase: str  # ASKING, RUNNING, DONE or FAILED
    changes: bool  # whether this action can change the analysis
    seconds: float = 0.0  # how long it took, on DONE and FAILED
    note: str = ""  # the question while asking; the reason when it failed
    # What the assistant asked for. A record of a call that does not say what it was called
    # with cannot be checked afterwards, or run again.
    arguments: dict[str, Any] = field(default_factory=dict)


__all__ = ["ASKING", "DONE", "FAILED", "RUNNING", "AgentEvent"]
