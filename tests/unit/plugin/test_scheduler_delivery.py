"""Every slot connected to a background task's `finished` gets the result."""

import threading

from karcytics_sdk.plugin.managed_task import FunctionalTask
from karcytics_sdk.plugin.runtime_services import LocalTaskScheduler


def test_no_result_is_lost_when_many_tasks_finish(qtbot):
    """A worker deleted while the pool thread was still emitting `finished` left out the last slots.

    Rare per task, so many.
    """
    scheduler = LocalTaskScheduler()
    received = []
    for batch in range(1, 101):
        for _ in range(20):
            connected = threading.Event()
            worker = scheduler.submit(FunctionalTask(lambda c=connected: c.wait(5), "test"), None)
            worker.finished.connect(lambda _results: received.append(1))
            del worker
            connected.set()
        qtbot.waitUntil(lambda n=batch * 20: len(received) == n, timeout=5000)
    qtbot.waitUntil(lambda: not scheduler._finished_workers, timeout=5000)
