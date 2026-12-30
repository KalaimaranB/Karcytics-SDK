"""The order in which a module's process starts up. Each constraint here has broken a real start.

`run()` is called in this process with every step recorded instead of done, so
the whole sequence can be read as one list. The end-to-end tests cover what the
steps do.
"""

from __future__ import annotations

import builtins
import threading

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QWidget

import karcytics_sdk.plugin as plugin_package
from karcytics_sdk.plugin import components, galactic_loader, hidden_start
from karcytics_sdk.plugin import logging as plugin_logging
from karcytics_sdk.plugin import ui_daemon_runtime as runtime
from karcytics_sdk.plugin.agent import AgentEndpoint


class Panel(QWidget):
    """A panel with the optional hooks a real one has."""

    data_ready = Signal()
    panel_ready = Signal()

    def __init__(self, steps):
        super().__init__()
        self.steps = steps
        self.workflows = []

    def begin_async_init(self):
        self.steps.append("begin_async_init")
        self.panel_ready.emit()
        self.data_ready.emit()

    def load_workflow(self, payload, filename=None):
        self.workflows.append((payload, filename))


class BarePanel(QWidget):
    """A panel with none of them."""


class Finished(BaseException):
    """Stands for the process being gone: nothing after the hard exit runs."""


@pytest.fixture
def start(monkeypatch, qapp):  # noqa: C901 - one recorded step after another
    """Runs `run()` and returns its steps; `during` is called where the event loop would run."""
    steps: list = []
    dispatchers: list[runtime.RequestDispatcher] = []
    names = (qapp.applicationName(), qapp.applicationDisplayName())

    def note(step, result=None):
        return lambda *_args, **_kwargs: (steps.append(step), result)[1]

    for name in (
        "read_launch_token",
        "_confirm_hub_theme_or_exit",
        "patch_macos_bundle_name",
        "set_windows_app_user_model_id",
        "_build_menu_bar",
        "_wire_academy_menu",
        "_wire_undo_menu",
        "_add_license_footer",
        "_reveal_panel_behind_loader",
    ):
        monkeypatch.setattr(runtime, name, note(name))
    monkeypatch.setattr(runtime, "_fetch_project_manager", note("_fetch_project_manager", "the project"))
    monkeypatch.setattr(plugin_package, "_preload_exports", note("_preload_exports"))
    monkeypatch.setattr(plugin_logging, "configure_plugin_logging", note("configure_plugin_logging"))
    monkeypatch.setattr(components, "apply_global_sdk_styles", note("apply_global_sdk_styles"))
    monkeypatch.setattr(runtime._RequestReader, "start", note("reader.start"))
    monkeypatch.setattr(AgentEndpoint, "attach", note("agent.attach"))
    monkeypatch.setattr(
        runtime, "send_event", lambda topic, payload=None: steps.append((topic, (payload or {}).get("message")))
    )

    real_import = builtins.__import__

    def importing(name, globals=None, *args, **kwargs):
        if name == "numpy" and (globals or {}).get("__name__", "").startswith("karcytics_sdk.plugin.ui_daemon"):
            steps.append("import numpy")
        return real_import(name, globals, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", importing)

    class Dispatcher(runtime.RequestDispatcher):
        def __init__(self):
            super().__init__()
            self.registered = []
            dispatchers.append(self)

        def register(self, method, handler):
            self.registered.append(method)
            super().register(method, handler)

    class Loader(QWidget):
        def set_module(self, title):
            steps.append(f"loader for {title}")

    class Window(runtime.ClosableMainWindow):
        def setCentralWidget(self, widget):
            steps.append(f"central widget: {type(widget).__name__}")
            super().setCentralWidget(widget)

        def set_overlay(self, widget):
            assert widget.parent() is self and self.centralWidget().size() == self.size()
            steps.append("overlay")
            super().set_overlay(widget)

        def showMaximized(self):
            steps.append("show")

    class Hidden(QObject):
        hidden = True

        def __init__(self, window, geometry, _on_revealed):
            super().__init__(window)
            steps.append(f"hidden start at {geometry}")

        def reveal(self, geometry, maximized):
            steps.append(f"reveal at {geometry}, {maximized}")

    monkeypatch.setattr(runtime, "RequestDispatcher", Dispatcher)
    monkeypatch.setattr(runtime, "ClosableMainWindow", Window)
    monkeypatch.setattr(galactic_loader, "GalacticLoader", Loader)
    monkeypatch.setattr(hidden_start, "HiddenStart", Hidden)
    monkeypatch.delenv("KARCYTICS_HOST_LOADER", raising=False)
    monkeypatch.delenv("KARCYTICS_PENDING_WORKFLOW", raising=False)

    def hard_exit(code):
        steps.append(f"hard exit {code}")
        raise Finished

    monkeypatch.setattr(runtime, "_hard_exit", hard_exit)

    def run(panel_type=Panel, during=None, **options):
        def event_loop():
            steps.append("event loop")
            qapp.processEvents()
            if during is not None:
                during(dispatchers[0])
                qapp.processEvents()
            return 3

        monkeypatch.setattr(QApplication, "exec", staticmethod(event_loop))

        def panel_factory():
            steps.append("panel_factory")
            return panel_type(steps) if panel_type is Panel else panel_type()

        with pytest.raises(Finished):
            runtime.run(panel_factory, window_title="Test Module", plugin_id="test", **options)
        return steps

    run.dispatchers = dispatchers
    yield run
    qapp.setApplicationName(names[0])
    qapp.setApplicationDisplayName(names[1])


BEFORE_THE_WINDOW = [
    "read_launch_token",
    "import numpy",
    "_preload_exports",
    "configure_plugin_logging",
    ("loading_progress", "Starting…"),
    "_confirm_hub_theme_or_exit",
    "patch_macos_bundle_name",
    "set_windows_app_user_model_id",
    ("loading_progress", "Opening the workspace…"),
    "apply_global_sdk_styles",
    "_build_menu_bar",
    "_fetch_project_manager",
]


def _hook(name, fails=False):
    def hook(window, panel):
        panel.steps.append(name)
        assert window.project_manager == "the project"
        if fails:
            raise RuntimeError(f"{name} is broken")

    return hook


@pytest.mark.parametrize("hooks_fail", [False, True])
def test_a_start_that_draws_its_own_loader(start, hooks_fail):
    steps = start(
        on_panel_ready=_hook("on_panel_ready", hooks_fail), configure_menus=_hook("configure_menus", hooks_fail)
    )
    assert steps == [
        *BEFORE_THE_WINDOW,
        "loader for Test Module",
        "central widget: Loader",
        "reader.start",
        "show",
        ("ready", None),
        ("loading_progress", "Building the workspace…"),
        "panel_factory",
        "agent.attach",
        "_wire_academy_menu",
        "_wire_undo_menu",
        "on_panel_ready",
        "configure_menus",
        "central widget: Panel",
        "_add_license_footer",
        "overlay",
        "_reveal_panel_behind_loader",
        "event loop",
        "begin_async_init",
        ("panel_data_ready", None),
        "hard exit 3",
    ]


def test_a_start_behind_the_hubs_loader(start, monkeypatch):
    monkeypatch.setenv("KARCYTICS_HOST_LOADER", "[1, 2, 300, 400]")

    def during(dispatcher):
        assert dispatcher.dispatch({"method": "focus"}) == {"status": "ok"}
        arguments = {"geometry": [5, 6, 7, 8], "maximized": 1}
        assert dispatcher.dispatch({"method": "reveal", "kwargs": arguments}) == {"status": "ok"}

    assert start(during=during) == [
        *BEFORE_THE_WINDOW,
        "reader.start",
        "hidden start at [1, 2, 300, 400]",
        ("ready", None),
        ("loading_progress", "Building the workspace…"),
        "panel_factory",
        "agent.attach",
        "_wire_academy_menu",
        "_wire_undo_menu",
        "central widget: Panel",
        "_add_license_footer",
        "event loop",
        "begin_async_init",
        ("loading_progress", "Drawing the workspace…"),
        ("panel_data_ready", None),
        "reveal at [5, 6, 7, 8], True",
        "hard exit 3",
    ]


def test_a_hidden_panel_with_nothing_to_load_is_ready_at_once(start, monkeypatch):
    monkeypatch.setenv("KARCYTICS_HOST_LOADER", "[1, 2, 300, 400]")
    steps = start(BarePanel)
    assert steps[-3:] == [("panel_data_ready", None), "event loop", "hard exit 3"]


def test_a_plugins_own_handlers_are_registered_last_and_win(start):
    def during(dispatcher):
        assert dispatcher.dispatch({"method": "focus"}) == "mine"

    start(during=during, extra_handlers={"mine": lambda _kwargs: None, "focus": lambda _kwargs: "mine"})
    assert start.dispatchers[0].registered == [
        "exit",
        "close_requested",
        "academy_open",
        "agent_actions",
        "agent_run",
        "theme_changed",
        "reveal",
        "focus",
        "inject_workflow",
        "dispatch_event",
        "mine",
        "focus",
    ]


def _inject(dispatcher):
    arguments = {"payload": {"a": 1}, "filename": "x.json", "metadata": {"m": 2}}
    assert dispatcher.dispatch({"method": "inject_workflow", "kwargs": arguments}) == {"status": "ok"}


def test_a_workflow_for_a_running_panel_gets_what_the_panel_accepts(start):
    panels = []
    start(during=_inject, on_panel_ready=lambda _window, panel: panels.append(panel))
    assert panels[0].workflows == [({"a": 1}, "x.json")]  # it takes no metadata


def test_loading_waits_for_a_workflow_that_is_on_its_way(start, monkeypatch):
    monkeypatch.setenv("KARCYTICS_PENDING_WORKFLOW", "1")
    panels, before = [], []

    def during(dispatcher):
        before.extend(panels[0].steps)
        _inject(dispatcher)

    steps = start(during=during, on_panel_ready=lambda _window, panel: panels.append(panel))
    assert "begin_async_init" not in before and "begin_async_init" in steps
    panel = panels[0]
    assert (panel._deferred_workflow_payload, panel._deferred_workflow_filename) == ({"a": 1}, "x.json")
    assert panel._deferred_workflow_metadata == {"m": 2}
    assert panel.workflows == []


def test_a_workflow_that_fails_to_load_is_reported(start):
    def broken(_window, panel):
        panel.load_workflow = lambda _payload: 1 / 0

    assert ("workflow_injection_failed", None) in start(during=_inject, on_panel_ready=broken)


@pytest.mark.parametrize("by_the_hub", [True, False])
def test_only_a_close_by_the_user_is_reported(start, by_the_hub):
    windows = []

    def during(dispatcher):
        if by_the_hub:
            assert dispatcher.dispatch({"method": "exit"}) == {"status": "ok"}
        else:
            windows[0].close()

    steps = start(during=during, on_panel_ready=lambda window, _panel: windows.append(window))
    assert (("window_closed", None) in steps) is not by_the_hub
    assert steps[-1] == "hard exit 3"


def test_a_request_read_on_another_thread_is_answered_on_the_gui_thread(start, monkeypatch):
    bridges, ran_on, answers = [], [], []

    class Reader:
        def __init__(self, bridge, _logger):
            bridges.append(bridge)

        def start(self):
            """Nothing to read: the test sends the frames."""

    monkeypatch.setattr(runtime, "_RequestReader", Reader)
    monkeypatch.setattr(runtime, "write_frame", answers.append)

    def where(_kwargs):
        ran_on.append(threading.current_thread())
        return "here"

    def during(_dispatcher):
        frames = [
            {"kind": "request", "request_id": 7, "method": "where", "kwargs": {}},
            {"kind": "event", "topic": "stray"},
            {"kind": "request", "request_id": 8, "method": "nothing"},
        ]
        thread = threading.Thread(target=lambda: [bridges[0].request_received.emit(frame) for frame in frames])
        thread.start()
        thread.join()
        assert ran_on == []

    start(during=during, extra_handlers={"where": where})
    assert ran_on == [threading.main_thread()]
    assert answers == [
        {"kind": "response", "request_id": 7, "payload": "here"},
        {"kind": "response", "request_id": 8, "payload": {"error": "Unknown method 'nothing'"}},
    ]
