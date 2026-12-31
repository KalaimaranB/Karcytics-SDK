"""Garbage is collected on the GUI thread only, and a freeze is reported with what held it."""

from __future__ import annotations

import gc
import sys
import threading
import time

import pytest

from karcytics_sdk.plugin.gui_thread import GuiThreadGC, StallWatch, take_short_turns


@pytest.fixture
def collector(qapp):
    made = GuiThreadGC()
    made.start()
    yield made
    made.stop()


class _Cycle:
    """Garbage only the cyclic collector frees; notes the thread it went on."""

    def __init__(self, died_on: list[int]) -> None:
        self.me = self
        self._died_on = died_on

    def __del__(self) -> None:
        self._died_on.append(threading.get_ident())


def test_a_worker_never_collects_the_gui_thread_does(collector, qtbot):
    died_on: list[int] = []

    def work() -> None:
        for _ in range(3000):
            _Cycle(died_on)

    worker = threading.Thread(target=work)
    worker.start()
    worker.join()
    assert died_on == []
    qtbot.waitUntil(lambda: len(died_on) == 3000, timeout=5000)
    assert set(died_on) == {threading.get_ident()}


def test_every_generation_is_collected_in_turn(collector):
    seen = set()
    for _ in range(400):
        kept = [[] for _ in range(gc.get_threshold()[0] + 100)]
        seen.add(collector.check())
        del kept
    assert seen == {0, 1, 2}


def test_nothing_due_collects_nothing(collector):
    gc.collect()
    assert collector.check() == -1


def test_stopping_gives_collection_back(qapp):
    made = GuiThreadGC()
    made.start()
    assert not gc.isenabled()
    made.stop()
    assert gc.isenabled()


def _hold_the_window(seconds: float) -> None:
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        time.sleep(0.005)


def test_a_freeze_is_reported_with_what_held_it(qtbot):
    stalls: list[tuple[float, list[tuple[str, int]]]] = []
    watch = StallWatch(lambda ms, stacks: stalls.append((ms, stacks)), limit_ms=120)
    watch.start()
    try:
        qtbot.wait(100)
        _hold_the_window(0.4)
        qtbot.waitUntil(lambda: bool(stalls), timeout=2000)
    finally:
        watch.stop()
    ms, stacks = max(stalls)
    assert ms >= 390
    assert "_hold_the_window" in stacks[0][0]


def test_short_turns_hand_over_ten_times_sooner_than_python_does():
    before = sys.getswitchinterval()
    try:
        take_short_turns()
        assert sys.getswitchinterval() == pytest.approx(0.0005)
    finally:
        sys.setswitchinterval(before)


def test_a_late_window_with_no_module_code_running_is_not_reported_as_held(caplog):
    """The watch samples the GUI thread; a sample of the event loop itself blames nobody.

    Those stalls are Qt's own work or the computer being busy, and reporting them as the
    module holding the window sent people looking for a line that was never running.
    """
    import logging

    from karcytics_sdk.plugin.gui_thread import _log_stall, idle_stack

    loop = "gui_thread.py:151 run_answering < ui_daemon_runtime.py:1221 run < ui_daemon.py:294 main"
    work = "fcs_reader.py:79 read_layout < footprint.py:127 estimate < " + loop
    assert idle_stack(loop)
    assert not idle_stack(work)

    with caplog.at_level(logging.INFO):
        _log_stall(475.0, [])  # nothing sampled at all
        _log_stall(422.0, [(loop, 1)])
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert all("none of the module's own code" in r.message for r in caplog.records)

    caplog.clear()
    with caplog.at_level(logging.INFO):
        _log_stall(2_084.0, [(work, 62), (loop, 2)])
    held = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(held) == 1 and "read_layout" in held[0].getMessage()
