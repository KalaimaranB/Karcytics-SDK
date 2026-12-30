"""The README's plugin example is a working plugin, so it can't drift from the contract again."""

from __future__ import annotations

import inspect
import re
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

import karcytics_sdk.plugin
from karcytics_sdk.plugin import PluginBase, ui_daemon_runtime
from karcytics_sdk.plugin.context import PluginContext
from karcytics_sdk.plugin.manifest import PluginManifest
from karcytics_sdk.plugin.manifest_parser import ManifestParser

README = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")


@pytest.fixture
def example(tmp_path) -> Path:
    """A folder with the example's three files, each written where its heading says."""
    files = re.findall(r"### \d\. `(.+?)`\n.*?```\w+\n(.*?)```", README, re.DOTALL)
    assert [name.rsplit("/", 1)[-1] for name, _ in files] == ["pyproject.toml", "__init__.py", "ui_daemon.py"]
    for name, content in files:
        file = tmp_path / "my_plugin" / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
    return tmp_path / "my_plugin"


def test_the_manifest_is_valid(example):
    assert ManifestParser().parse_file(example / "pyproject.toml")["id"] == "my_plugin"


@pytest.fixture
def started(example, monkeypatch) -> dict:
    """The example's ui_daemon.py run as the Hub would, up to where it opens the window."""
    calls: dict = {}

    def record(panel_factory, **options):
        inspect.signature(ui_daemon_runtime.run).bind(panel_factory, **options)
        calls.update(options, panel_factory=panel_factory)

    monkeypatch.setattr(karcytics_sdk.plugin, "run_ui_daemon", record, raising=False)
    monkeypatch.setattr(sys, "path", list(sys.path))
    runpy.run_path(str(example / "src/karcytics_plugins/my_plugin/ui_daemon.py"), run_name="__main__")
    yield calls
    for name in [n for n in sys.modules if n.split(".")[0] == "karcytics_plugins"]:
        del sys.modules[name]


def test_the_script_opens_the_panel_which_counts_and_undoes(started):
    assert started["plugin_id"] == "my_plugin"
    panel = started["panel_factory"]()
    assert isinstance(panel, PluginBase)
    panel.count_one()
    panel.count_one()
    assert panel.label.text() == "Counted 2"
    assert panel.undo() and panel.label.text() == "Counted 1"


def test_the_entry_point_returns_the_panel(example, started):
    manifest = PluginManifest.from_pyproject_toml((example / "pyproject.toml").read_text(encoding="utf-8"))
    module, function = manifest.entry_point.split(":")
    initialize = getattr(sys.modules[module], function)
    panel = initialize(PluginContext({}, manifest))
    panel.count_one()
    assert panel.get_state().to_dict() == {"count": 1}  # what a saved workflow holds


def test_the_standalone_preview_runs():
    (code,) = re.findall(r"## 📘 Standalone Preview Support.*?```python\n(.*?)```", README, re.DOTALL)
    ends_itself = code.replace("sys.exit(app.exec())", "app.processEvents()")
    assert ends_itself != code
    subprocess.run([sys.executable, "-c", ends_itself], check=True, timeout=50)


def test_the_commands_it_names_exist():
    known = subprocess.run([sys.executable, "-m", "karcytics_sdk.cli.main", "--help"], capture_output=True, text=True)
    for command in re.findall(r"karcytics-sdk ([a-z-]+) ?[<\n]", README):
        assert command in known.stdout, command
