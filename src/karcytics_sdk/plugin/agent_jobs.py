"""Long assistant jobs: a `compute` action starts work and returns at once; `get_job` reports it.

A clustering run can take minutes, longer than the Hub waits for one call. So a
`compute` handler starts the module's own worker (the same one its window
uses, so the window shows the run as usual), ties it to a job, and returns
`job.started()`. The SDK then offers two actions to the assistant:

- `get_job(job_id)`: progress while it runs, then the handler's result;
- `cancel_job(job_id)`: stops it, through the module's own cancel.

The worker reports with `job.progress()`, `job.finish()` and `job.fail()`,
from any thread. A module whose user cancels in the window calls
`job.cancel()` too, so the assistant hears it.

    def run_clustering(ctx, population, markers):
        job = ctx.jobs.create(f"Clustering {population}")
        worker = service.start(population, markers)
        worker.progress.connect(job.progress)
        worker.finished.connect(lambda result: job.finish(summarise(result)))
        worker.failed.connect(job.fail)
        job.on_cancel(worker.cancel)
        return job.started()
"""

from __future__ import annotations

import itertools
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

RUNNING, DONE, FAILED, CANCELLED = "running", "done", "failed", "cancelled"
FINISHED = (DONE, FAILED, CANCELLED)
GET_JOB, CANCEL_JOB = "get_job", "cancel_job"
# Finished jobs kept for get_job; the oldest go first.
KEEP_FINISHED = 20
# What get_job suggests between polls while a job runs.
POLL_AFTER_S = 5

logger = logging.getLogger(__name__)


@dataclass
class AgentJob:
    """One long run. Thread-safe: the module's worker reports from its own thread."""

    job_id: str
    title: str
    started_at: float = field(default_factory=time.monotonic)
    status: str = RUNNING
    fraction: float | None = None
    message: str = ""
    result: Any = None
    error: str = ""
    changes: bool = False  # whether the run alters the analysis, for what the window shows
    _cancellers: list[Callable[[], Any]] = field(default_factory=list, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _ended_at: float | None = field(default=None, repr=False)
    _moved: Callable[[AgentJob], None] | None = field(default=None, repr=False)

    def started(self) -> dict[str, Any]:
        """What a compute handler returns: the job id and how to follow it."""
        return {
            "job_id": self.job_id,
            "status": RUNNING,
            "title": self.title,
            "how_to_read": (
                f"This runs in the background. Call {GET_JOB} with this job_id to see its "
                f"progress and, when done, its result; {CANCEL_JOB} stops it."
            ),
        }

    def progress(self, fraction: float | None = None, message: str = "") -> None:
        """Report progress: `fraction` 0 to 1 (None: unknown) and a short message."""
        with self._lock:
            if self.status != RUNNING:
                return
            if fraction is not None:
                self.fraction = min(1.0, max(0.0, float(fraction)))
            if message:
                self.message = message

    def finish(self, result: Any) -> None:
        """The run is done; `result` is what get_job returns (any action result)."""
        self._end(DONE, result=result)

    def fail(self, error: str | BaseException) -> None:
        self._end(FAILED, error=str(error) or type(error).__name__)

    def cancel(self) -> bool:
        """Stop the run. False if it had already finished. Runs the module's cancel callbacks."""
        if not self._end(CANCELLED):
            return False
        for cancel in list(self._cancellers):
            try:
                cancel()
            except Exception:
                continue
        return True

    def on_cancel(self, callback: Callable[[], Any]) -> None:
        """Call `callback` (the module's own stop) when the job is cancelled."""
        self._cancellers.append(callback)

    def _end(self, status: str, *, result: Any = None, error: str = "") -> bool:
        with self._lock:
            if self.status != RUNNING:
                return False
            self.status, self.result, self.error = status, result, error
            self._ended_at = time.monotonic()
            if status == DONE:
                self.fraction = 1.0
        self._tell()
        return True

    def _tell(self) -> None:
        """Say that this job started or ended, so the window can show it while it runs."""
        if self._moved is None:
            return
        try:
            self._moved(self)
        except Exception:  # an indicator's fault must never stop the work it indicates
            logger.warning("An assistant job watcher failed.", exc_info=True)

    def report(self) -> dict[str, Any]:
        """The job's state as get_job shows it, without the result itself."""
        with self._lock:
            end = self._ended_at or time.monotonic()
            out: dict[str, Any] = {
                "job_id": self.job_id,
                "title": self.title,
                "status": self.status,
                "elapsed_s": round(end - self.started_at, 1),
            }
            if self.fraction is not None:
                out["progress"] = round(self.fraction, 3)
            if self.message:
                out["message"] = self.message
            if self.status == RUNNING:
                out["poll_after_s"] = POLL_AFTER_S
            if self.status == FAILED:
                out["error"] = self.error
            return out


class AgentJobs:
    """The jobs one module's assistant actions started, newest last."""

    def __init__(self) -> None:
        self._jobs: OrderedDict[str, AgentJob] = OrderedDict()
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._watchers: list[Callable[[AgentJob], None]] = []

    def watching(self, watcher: Callable[[AgentJob], None]) -> None:
        """Be told when a job starts and when it ends, on the thread that did it.

        A long action is two moments to an onlooker: the call, which is over in a
        millisecond because it only starts the work, and the work, which is the part worth
        showing. Without this an indicator goes dark exactly when the run begins.
        """
        self._watchers.append(watcher)

    def create(self, title: str, changes: bool = False) -> AgentJob:
        with self._lock:
            job = AgentJob(f"job{next(self._ids)}", title, changes=changes, _moved=self._moved)
            self._jobs[job.job_id] = job
            self._forget_old()
        self._moved(job)
        return job

    def _moved(self, job: AgentJob) -> None:
        for watcher in list(self._watchers):
            try:
                watcher(job)
            except Exception:  # one indicator's fault must not silence the others
                logger.warning("An assistant job watcher failed.", exc_info=True)

    def get(self, job_id: str) -> AgentJob | None:
        with self._lock:
            self._forget_old()
            return self._jobs.get(job_id)

    def running(self) -> list[AgentJob]:
        with self._lock:
            return [j for j in self._jobs.values() if j.status == RUNNING]

    def _forget_old(self) -> None:
        """Drop the oldest finished jobs; the running ones are never forgotten."""
        finished = [i for i, j in self._jobs.items() if j.status in FINISHED]
        for job_id in finished[: max(0, len(finished) - KEEP_FINISHED)]:
            del self._jobs[job_id]


def declare_job_actions(actions: Any, result_type: type[Any]) -> None:
    """Add get_job and cancel_job to `actions` (an `AgentActions`), in its core group.

    `result_type` is `AgentResult`, passed in so this module needs no import of agent.py.
    """
    jobs: AgentJobs = actions.jobs

    def _job(job_id: str) -> AgentJob:
        job = jobs.get(job_id)
        if job is None:
            known = ", ".join(j.job_id for j in jobs.running()) or "none running"
            raise LookupError(f"No job {job_id!r} (running: {known}).")
        return job

    def get_job(job_id: str) -> Any:
        try:
            job = _job(job_id)
        except LookupError as exc:
            return {"error": str(exc)}
        report = job.report()
        if job.status != DONE:
            return report
        result: Any = job.result
        parts = list(result.parts) if isinstance(result, result_type) else [result]
        return result_type([report, *[p for p in parts if p is not None]])

    def cancel_job(job_id: str) -> dict[str, Any]:
        try:
            job = _job(job_id)
        except LookupError as exc:
            return {"error": str(exc)}
        stopped = job.cancel()
        return {**job.report(), "cancelled_now": stopped}

    schema = {
        "type": "object",
        "properties": {"job_id": {"type": "string", "description": "From the call that started it."}},
        "required": ["job_id"],
    }
    actions.add(
        GET_JOB,
        get_job,
        description="A background job's progress, and its result once done.",
        input_schema=schema,
        kind="read",
        sends=("summaries",),
    )
    actions.add(
        CANCEL_JOB,
        cancel_job,
        description="Stop a background job this assistant started.",
        input_schema=schema,
        kind="compute",
    )
