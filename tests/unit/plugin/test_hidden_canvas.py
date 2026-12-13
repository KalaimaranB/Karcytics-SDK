"""A canvas nobody can see doesn't spend time drawing."""

import pytest

pytest.importorskip("matplotlib")

from matplotlib.figure import Figure

from karcytics_sdk.plugin.rendering.mpl_canvas import LockedFigureCanvas


def test_a_hidden_canvas_draws_once_when_shown(qtbot, monkeypatch):
    canvas = LockedFigureCanvas(Figure())
    qtbot.addWidget(canvas)
    draws = []
    real = canvas._draw_now
    monkeypatch.setattr(canvas, "_draw_now", lambda: (draws.append(1), real()))

    canvas.draw_idle()
    canvas.draw_idle()
    qtbot.wait(50)
    assert draws == []

    canvas.show()
    qtbot.waitUntil(lambda: bool(draws), timeout=2000)
    qtbot.wait(50)
    shown = len(draws)
    canvas.draw_idle()
    qtbot.waitUntil(lambda: len(draws) == shown + 1, timeout=2000)
