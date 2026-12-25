"""The Hub asking a module to open one course or challenge (a roadmap station's button).

The Hub sends an ``academy_open`` request (``kind``: "course" or "challenge", ``id``) over the
control pipe. It may arrive while the module is still starting, before its panel exists, so a
request is held until ``attach`` gives the runner (``academy_driver.open_academy_item``), and
then runs on the next event-loop tick, after the reply has gone back. Only the latest request is
kept: a learner who clicked two stations wants the second.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Protocol

from PySide6.QtCore import QTimer

KINDS = ("course", "challenge")

Runner = Callable[[str, str], None]


class _Dispatcher(Protocol):
    def register(self, method: str, handler: Callable[[dict[str, Any]], dict[str, Any]]) -> None: ...


class AcademyIntents:
    """Receives ``academy_open`` and runs it once the module's panel can."""

    def __init__(self, dispatcher: _Dispatcher) -> None:
        self._runner: Runner | None = None
        self._pending: tuple[str, str] | None = None
        dispatcher.register("academy_open", self.handle)

    def handle(self, kwargs: Mapping[str, Any]) -> dict[str, Any]:
        """The request handler: check it, then run it now or hold it for the panel."""
        kind, item_id = kwargs.get("kind"), kwargs.get("id")
        if kind not in KINDS or not isinstance(item_id, str) or not item_id:
            raise ValueError("academy_open needs a kind (course or challenge) and an id")
        if self._runner is None:
            self._pending = (str(kind), item_id)
        else:
            self._run_later(self._runner, str(kind), item_id)
        return {"status": "ok"}

    def attach(self, runner: Runner) -> None:
        """The panel exists: run what is waiting, and anything that comes later, with ``runner``."""
        self._runner = runner
        if self._pending is not None:
            kind, item_id = self._pending
            self._pending = None
            self._run_later(runner, kind, item_id)

    @property
    def pending(self) -> tuple[str, str] | None:
        """The request waiting for the panel, if any."""
        return self._pending

    @staticmethod
    def _run_later(runner: Runner, kind: str, item_id: str) -> None:
        QTimer.singleShot(0, lambda: runner(kind, item_id))
