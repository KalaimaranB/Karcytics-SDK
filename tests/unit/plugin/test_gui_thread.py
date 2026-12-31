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
