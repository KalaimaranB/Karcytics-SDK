"""The AI assistant settings form, a module's page with it, and the gear that opens Preferences."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QMainWindow

from karcytics_sdk.plugin import assistant_settings as settings_page
from karcytics_sdk.plugin.agent import AgentActions, AgentEndpoint
from karcytics_sdk.plugin.assistant_settings import AssistantSettingsForm, assistant_page
from karcytics_sdk.plugin.ui_preferences import SDKPreferencesDialog
from karcytics_sdk.plugin.window_preferences import PreferencesButton, WindowPreferences

GROUPS = [
    {"id": "core", "title": "Core", "description": "", "default": "direct"},
    {"id": "clustering", "title": "Clustering", "description": "", "default": "on_request"},
]


class _Hub:
    def __init__(self, **found) -> None:
        self.found = {"available": True, "master": "full", "settings": {}, **found}
        self.calls: list[tuple[str, dict]] = []
        self.broken = False

    def call(self, method: str, **kwargs):
        if self.broken:
            raise ConnectionError("gone")
        self.calls.append((method, kwargs))
        return self.found if method == settings_page.GET_SETTINGS else {"status": "ok"}


@pytest.fixture
def hub() -> _Hub:
    return _Hub()


def test_the_form_gives_back_what_it_was_given_until_it_is_edited(qapp):
    form = AssistantSettingsForm()
    given = {"access": "read", "groups": {"clustering": "off"}, "events": True, "keywords": ["$CYT"]}
    form.show_settings({**given, "max_event_channels": 3}, GROUPS)
    shown = form.settings()
    assert {k: shown[k] for k in given} == given
    assert shown["max_event_channels"] == 3  # not on the form, and not lost by it


def test_an_edit_is_sent_with_only_the_groups_that_differ_from_the_module(qapp):
    form = AssistantSettingsForm()
    form.show_settings({}, GROUPS)
    sent: list[dict] = []
    form.changed.connect(sent.append)
    combo = form.group_combos["core"]
    combo.setCurrentIndex(combo.findData("off"))
    form.data_boxes["names"].setChecked(False)
    assert sent[-1]["groups"] == {"core": "off"}
    assert not form.data_boxes["hide_sample_names"].isEnabled()
    assert not form.max_events.isEnabled()


def test_the_page_saves_this_modules_settings_through_the_hub(qapp, hub):
    page = assistant_page(hub, "flow_cytometry", GROUPS)
    assert page is not None
    page.form.data_boxes["pictures"].setChecked(False)
    method, sent = hub.calls[-1]
    assert (method, sent["plugin_id"]) == (settings_page.SAVE_SETTINGS, "flow_cytometry")
    assert sent["settings"]["pictures"] is False

    page.hub_button.click()
    assert hub.calls[-1] == (settings_page.OPEN_HUB_PAGE, {"plugin_id": "flow_cytometry"})

    hub.broken = True
    page.form.data_boxes["pictures"].setChecked(True)
    assert "Not saved" in page.status.text()


def test_the_page_says_when_assistants_are_off_for_all_of_karcytics(qapp):
    page = assistant_page(_Hub(master="off"), "m", GROUPS)
    assert page is not None and "turned off in Karcytics" in page.master_label.text()


def test_no_page_without_tools_in_learner_mode_or_with_a_hub_that_has_none(qapp, hub):
    assert assistant_page(hub, "m", []) is None
    assert assistant_page(_Hub(available=False), "m", GROUPS) is None
    hub.broken = True
    assert assistant_page(hub, "m", GROUPS) is None


def _window(hub) -> QMainWindow:
    window = QMainWindow()
    preferences = WindowPreferences(window, hub)
    actions = AgentActions()
    actions.add("look", lambda: "ok", description="Look.")
    preferences.offer_assistant_page("m", AgentEndpoint(actions).describe_groups())
    return window


def test_every_module_with_assistant_tools_gets_the_page_and_the_gear_opens_it(qapp, monkeypatch, hub):
    titles: list[str] = []
    monkeypatch.setattr(
        SDKPreferencesDialog,
        "exec",
        lambda self: titles.extend(self.nav_list.item(i).text() for i in range(self.nav_list.count())),
    )
    hub.call = lambda method, **_kw: hub.found if method == settings_page.GET_SETTINGS else {}
    window = _window(hub)
    gear = PreferencesButton()
    window.setCentralWidget(gear)
    window.show()
    gear.click()
    assert titles == ["Theme", "AI Assistants"]


def test_the_gear_is_off_in_a_window_without_preferences(qapp):
    window = QMainWindow()  # a module run without the Hub
    gear = PreferencesButton()
    window.setCentralWidget(gear)
    window.show()
    assert not gear.isEnabled()
