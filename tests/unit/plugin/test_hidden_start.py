"""A module that starts out of sight while the Hub shows its loading window."""

import time

import pytest
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

from karcytics_sdk.host.core_services import CoreServicesServer
from karcytics_sdk.plugin.daemon import PluginUIDaemon
from karcytics_sdk.plugin.hidden_start import HOST_LOADER_ENV, match_frame, requested_geometry

WORKER = """
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QMessageBox
from karcytics_sdk.plugin.ui_daemon_runtime import run

class Panel(QLabel):
    data_ready = Signal()
    def begin_async_init(self):
        if ASK:
            QMessageBox(QMessageBox.Icon.Warning, "t", "Some samples failed", parent=self).exec()
        self.data_ready.emit()

def look(_kwargs):
    w = next(w for w in QApplication.topLevelWidgets() if isinstance(w, QMainWindow))
    return {"on_screen": w.isVisible() and not w.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen),
            "laid_out": w.centralWidget().isVisible(), "size": [w.width(), w.height()]}

def answer(_kwargs):
    QTimer.singleShot(0, lambda: QApplication.activeModalWidget().accept())
    return {}

run(Panel, extra_handlers={"look": look, "answer": answer})
"""


@pytest.fixture
def core_services():
    server = CoreServicesServer()
    server.register("theme.get_current_colors", lambda _kwargs: {"BG_DARKEST": "#0a0a0a"})
    server.start()
    PluginUIDaemon.set_core_services(server.port, server.token)
    yield
    PluginUIDaemon._core_services_port = None
    PluginUIDaemon._core_services_token = None
    server.stop()


@pytest.fixture
def start(core_services, tmp_path):  # noqa: ARG001
    started = []

    def _start(plugin_id, geometry, ask=False):
        script = tmp_path / f"{plugin_id}.py"
        script.write_text(f"ASK = {ask}\n{WORKER}", encoding="utf-8")
        daemon = PluginUIDaemon.get_instance(plugin_id, daemon_script_path=script)
        started.append(plugin_id)
        daemon.host_loader_geometry = geometry
        events = []
        daemon.event_received.connect(lambda topic, payload: events.append((topic, payload)))
        daemon.ensure_started()
        return daemon, events

    yield _start
    for plugin_id in started:
        PluginUIDaemon.stop_instance(plugin_id)


def _wait_for(events, topic):
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        QApplication.processEvents()
        found = [p for t, p in events if t == topic]
        if found:
            return found[0]
        time.sleep(0.02)
    raise AssertionError(f"no {topic!r} in {[t for t, _ in events]}")


def test_stays_hidden_until_revealed_in_the_loaders_place(start):
    daemon, events = start("hidden_start", [40, 60, 700, 500])

    assert _wait_for(events, "ready")["hidden"] is True
    _wait_for(events, "panel_data_ready")
    daemon.call("focus", {})  # the Hub's "Bring to Front" mid-load
    before = daemon.call("look", {})
    assert before == {"on_screen": False, "laid_out": True, "size": [700, 500]}

    daemon.call("reveal", {"geometry": [40, 60, 640, 480], "maximized": False})
    _wait_for(events, "window_revealed")
    assert daemon.call("look", {}) == {"on_screen": True, "laid_out": True, "size": [640, 480]}


def test_a_question_while_starting_reveals_the_window(start):
    daemon, events = start("hidden_start_dialog", [40, 60, 700, 500], ask=True)

    _wait_for(events, "window_revealed")
    assert daemon.call("look", {})["on_screen"] is True
    daemon.call("answer", {})
    _wait_for(events, "panel_data_ready")
    daemon.call("reveal", {"geometry": [40, 60, 640, 480]})  # late, and harmless
    assert [t for t, _ in events].count("window_revealed") == 1


def test_without_a_host_loader_the_window_shows_itself(start):
    daemon, events = start("not_hidden_start", None)

    assert _wait_for(events, "ready")["hidden"] is False
    assert daemon.call("look", {})["on_screen"] is True


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, (False, None)), ("[1, 2, 3, 4]", (True, [1, 2, 3, 4])), ("[]", (True, None)), ("nope", (True, None))],
)
def test_requested_geometry(monkeypatch, value, expected):
    monkeypatch.delenv(HOST_LOADER_ENV, raising=False)
    if value is not None:
        monkeypatch.setenv(HOST_LOADER_ENV, value)
    assert requested_geometry() == expected


@pytest.mark.parametrize(
    ("contents", "title_bar", "expected"),
    [
        (QRect(0, 65, 1728, 976), 28, QRect(0, 61, 1728, 980)),  # the Hub's title bar is taller
        (QRect(0, 61, 1728, 980), 32, QRect(0, 65, 1728, 976)),  # and shorter
        (QRect(0, 61, 1728, 980), 28, QRect(0, 61, 1728, 980)),
        (QRect(200, 300, 900, 600), 28, QRect(200, 300, 900, 600)),  # not filling the screen
    ],
)
def test_the_window_fills_the_same_space_as_the_loader(contents, title_bar, expected):
    assert match_frame(contents, title_bar, screen_top=33) == expected
