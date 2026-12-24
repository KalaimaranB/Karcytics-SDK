"""Assistant actions across a real module process, called the way the Hub calls them.

Spawns a worker through `ui_daemon_runtime.run(..., agent_actions=...)` and
drives it with `PluginUIDaemon.call`, so the wire shape the Hub's agent bridge
depends on (docs/internal/32_Agent_Bridge.md in the Hub) is pinned here.
"""

from __future__ import annotations

import base64

import pytest

from karcytics_sdk.host.core_services import CoreServicesServer
from karcytics_sdk.plugin.daemon import PluginUIDaemon

WORKER = """
from PySide6.QtWidgets import QLabel
from karcytics_sdk.plugin.agent import AgentActionError, AgentActions, AgentImage, AgentResult
from karcytics_sdk.plugin.ui_daemon_runtime import run


class Panel(QLabel):
    def __init__(self):
        super().__init__("gates: none")
        self.gates = []
        self.resize(300, 200)


def build_actions(panel):
    actions = AgentActions()

    @actions.action()
    def list_gates():
        \"\"\"List the gates.\"\"\"
        return {"gates": panel.gates}

    @actions.action(
        mutates=True,
        input_schema={"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
    )
    def add_gate(name):
        \"\"\"Add a gate.\"\"\"
        if name in panel.gates:
            raise AgentActionError(f"A gate called {name} already exists.")
        panel.gates.append(name)
        panel.setText("gates: " + ", ".join(panel.gates))
        return f"Added {name}."

    @actions.action()
    def snapshot():
        \"\"\"Picture of the panel.\"\"\"
        return AgentResult([AgentImage.from_widget(panel), panel.text()])

    return actions


if __name__ == "__main__":
    run(Panel, window_title="Agent Test Module", plugin_id="agent_e2e", agent_actions=build_actions)
"""

NO_ACTIONS_WORKER = """
from PySide6.QtWidgets import QLabel
from karcytics_sdk.plugin.ui_daemon_runtime import run

if __name__ == "__main__":
    run(lambda: QLabel("plain"), window_title="Plain Module", plugin_id="agent_e2e_plain")
"""


@pytest.fixture(autouse=True)
def core_services():
    server = CoreServicesServer()
    server.register("theme.get_current_colors", lambda _kwargs: {"BG_DARKEST": "#0a0a0a"})
    server.start()
    PluginUIDaemon.set_core_services(server.port, server.token)
    yield server
    PluginUIDaemon._core_services_port = None
    PluginUIDaemon._core_services_token = None
    server.stop()


def _start(tmp_path, plugin_id, code):
    script = tmp_path / f"{plugin_id}.py"
    script.write_text(code, encoding="utf-8")
    return PluginUIDaemon.start_instance(plugin_id, daemon_script_path=script)


def test_actions_are_listed_and_run_on_the_live_panel(tmp_path):
    plugin_id = "agent_e2e"
    daemon = _start(tmp_path, plugin_id, WORKER)
    try:
        listed = daemon.call("agent_actions", {}, timeout=20)
        assert listed["protocol"] == 2
        assert listed["ready"] is True
        by_name = {a["name"]: a for a in listed["actions"]}
        assert set(by_name) == {"list_gates", "add_gate", "snapshot"}
        assert by_name["add_gate"]["mutates"] is True
        assert by_name["add_gate"]["input_schema"]["required"] == ["name"]

        added = daemon.call("agent_run", {"name": "add_gate", "arguments": {"name": "Lymphocytes"}}, timeout=20)
        assert added == {"content": [{"type": "text", "text": "Added Lymphocytes."}], "isError": False}

        again = daemon.call("agent_run", {"name": "add_gate", "arguments": {"name": "Lymphocytes"}}, timeout=20)
        assert again["isError"] is True
        assert "already exists" in again["content"][0]["text"]

        bad = daemon.call("agent_run", {"name": "add_gate", "arguments": {}}, timeout=20)
        assert bad["isError"] is True

        listed_gates = daemon.call("agent_run", {"name": "list_gates", "arguments": {}}, timeout=20)
        assert '"Lymphocytes"' in listed_gates["content"][0]["text"]

        snap = daemon.call("agent_run", {"name": "snapshot", "arguments": {}}, timeout=20)
        image, caption = snap["content"]
        assert image["mimeType"] == "image/png"
        assert base64.b64decode(image["data"]).startswith(b"\x89PNG")
        assert caption["text"] == "gates: Lymphocytes"
    finally:
        PluginUIDaemon.stop_instance(plugin_id)


def test_a_module_without_actions_reports_none(tmp_path):
    plugin_id = "agent_e2e_plain"
    daemon = _start(tmp_path, plugin_id, NO_ACTIONS_WORKER)
    try:
        assert daemon.call("agent_actions", {}, timeout=20) == {
            "protocol": 2,
            "ready": True,
            "actions": [],
            "groups": [],
        }
        result = daemon.call("agent_run", {"name": "anything", "arguments": {}}, timeout=20)
        assert result["isError"] is True
    finally:
        PluginUIDaemon.stop_instance(plugin_id)
