"""What an AI assistant may do and see in one module: the settings form, and a module's page with it.

The Hub keeps these settings (Preferences → AI Assistants) and applies them to
every assistant request. `AssistantSettingsForm` is the one form for them: the
Hub shows it per module, and `AssistantPreferencesPage` shows it in the
module's own Preferences, reading and saving through the Hub. Both sides pass
the settings as the Hub stores them: the data fields of `AgentPolicy`, the
module's own `access` and its changed `groups`.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QFormLayout, QLabel, QVBoxLayout, QWidget

from . import agent_policy as policy
from .components import (
    BioCaptionLabel,
    BioComboBox,
    BioLineEdit,
    BioScrollArea,
    BioSpinBox,
    BioStatusLabel,
    HeaderLabel,
    SecondaryButton,
)
from .plugin_theme import theme_manager

logger = logging.getLogger(__name__)

PAGE_TITLE = "AI Assistants"
GET_SETTINGS = "agent.get_module_settings"
SAVE_SETTINGS = "agent.set_module_settings"
OPEN_HUB_PAGE = "agent.open_preferences"

SAME_AS_MASTER = "same"
MASTER_OFF = "off"
_MASTER = {
    MASTER_OFF: "AI assistants are turned off in Karcytics, so nothing can connect. "
    "Your choices here apply once they are turned on.",
    policy.READ_ONLY: "Karcytics lets AI assistants look at your work, not change it. "
    "This module can allow less than that, never more.",
    policy.FULL: "Karcytics lets AI assistants look at your work and change it. This module can allow less than that.",
}
_ACCESS = [
    (SAME_AS_MASTER, "Same as Karcytics"),
    (MASTER_OFF, "Off"),
    (policy.READ_ONLY, "Read only"),
    (policy.FULL, "Read and change"),
]
_MODES = [(policy.DIRECT, "Offered"), (policy.ON_REQUEST, "When it asks"), (policy.OFF, "Off")]
_ASK = [
    (policy.ASK_NEVER, "Never"),
    (policy.ASK_DESTRUCTIVE, "Before deleting things"),
    (policy.ASK_CHANGES, "Before every change"),
]
_DATA = [
    ("names", "Names (samples, channels, populations, keywords)"),
    ("hide_sample_names", "Hide sample names: show them as S1, S2…"),
    ("summaries", "Summary numbers (counts, percentages, statistics)"),
    ("pictures", "Pictures of plots"),
    ("events", "Per-cell values"),
]
_SAVE_FILES = ("may_save_files", "Save files in the project folder")
_BOX_STYLE = (
    "QCheckBox { color: {FG_PRIMARY}; background: transparent; spacing: 8px; }"
    "QCheckBox:disabled { color: {FG_DISABLED}; }"
    "QCheckBox::indicator { width: 13px; height: 13px; border-radius: 3px;"
    " border: 1px solid {FG_SECONDARY}; background: {BG_DARK}; }"
    "QCheckBox::indicator:checked { border-color: {ACCENT_PRIMARY}; background: {ACCENT_PRIMARY}; }"
    "QCheckBox::indicator:disabled { border-color: {BORDER}; }"
)


def _combo(options: list[tuple[str, str]], value: str, name: str) -> BioComboBox:
    combo = BioComboBox()
    combo.setObjectName(name)
    for key, label in options:
        combo.addItem(label, key)
    combo.setCurrentIndex(max(combo.findData(value), 0))
    return combo


class AssistantSettingsForm(QWidget):
    """One module's access, tool groups, shared data and when to ask. `changed` on every edit."""

    changed = Signal(object)  # the settings, as `settings()` gives them

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._form = QFormLayout(self)
        self._form.setContentsMargins(0, 4, 0, 0)
        self._form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._given: dict[str, Any] = {}
        self._defaults: dict[str, str] = {}
        self.group_combos: dict[str, BioComboBox] = {}
        self.data_boxes: dict[str, QCheckBox] = {}

    def show_settings(self, settings: Mapping[str, Any], groups: Sequence[Mapping[str, Any]]) -> None:
        """Draw `settings` (missing fields: the defaults) for a module that declares `groups`."""
        while self._form.rowCount():
            self._form.removeRow(0)
        self._given = {**policy.AgentPolicy().to_wire(), "access": SAME_AS_MASTER, **settings}
        self._defaults = {g["id"]: g.get("default", policy.DIRECT) for g in groups}
        self._add_access_and_groups(groups)
        self._add_data()
        self.ask_combo = _combo(_ASK, self._given["ask_before"], "agent_module_ask")
        self._add_row("Ask me first", self.ask_combo)
        for combo in (self.access_combo, self.ask_combo, *self.group_combos.values()):
            combo.currentIndexChanged.connect(self._on_edited)
        for box in self.data_boxes.values():
            box.toggled.connect(self._on_edited)
        self.max_events.valueChanged.connect(self._on_edited)
        self.keywords_field.editingFinished.connect(self._on_edited)
        self._sync_enabled()

    def _add_row(self, label: str, field: QWidget) -> None:
        text = QLabel(label)
        theme_manager.apply_style(text, "color: {FG_PRIMARY}; background: transparent;")
        self._form.addRow(text, field)

    def _add_access_and_groups(self, groups: Sequence[Mapping[str, Any]]) -> None:
        self.access_combo = _combo(_ACCESS, self._given["access"], "agent_module_access")
        self._add_row("Access", self.access_combo)
        chosen = self._given.get("groups") or {}
        self.group_combos = {}
        for group in groups:
            gid = group["id"]
            combo = _combo(_MODES, chosen.get(gid, self._defaults[gid]), f"agent_group_{gid}")
            combo.setToolTip(group.get("description", ""))
            self.group_combos[gid] = combo
            self._add_row(f"{group.get('title', gid)} tools", combo)

    def _add_data(self) -> None:
        self.data_boxes = {}
        for key, label in _DATA:
            self._add_box("May share" if key == "names" else "", key, label)
        self.max_events = BioSpinBox()
        self.max_events.setObjectName("agent_max_events")
        self.max_events.setRange(100, 100_000)
        self.max_events.setSingleStep(500)
        self.max_events.setValue(int(self._given["max_events"]))
        self.max_events.setSuffix(" cells at most")
        self._add_row("", self.max_events)
        self._add_box("May also", *_SAVE_FILES)
        self.keywords_field = BioLineEdit(", ".join(self._given["keywords"] or ()))
        self.keywords_field.setObjectName("agent_keywords")
        self.keywords_field.setPlaceholderText("All keywords (or list some: $CYT, $DATE)")
        self._add_row("Keywords", self.keywords_field)

    def _add_box(self, label: str, key: str, text: str) -> None:
        box = QCheckBox(text)
        box.setObjectName(f"agent_data_{key}")
        box.setChecked(bool(self._given[key]))
        theme_manager.apply_style(box, _BOX_STYLE)
        self.data_boxes[key] = box
        self._add_row(label, box)

    def _sync_enabled(self) -> None:
        self.data_boxes["hide_sample_names"].setEnabled(self.data_boxes["names"].isChecked())
        self.max_events.setEnabled(self.data_boxes["events"].isChecked())

    def _on_edited(self) -> None:
        self._sync_enabled()
        self.changed.emit(self.settings())

    def settings(self) -> dict[str, Any]:
        """The settings as the form shows them; fields it doesn't show are kept as given."""
        words = [k.strip() for k in self.keywords_field.text().split(",") if k.strip()]
        return {
            **self._given,
            **{key: box.isChecked() for key, box in self.data_boxes.items()},
            "access": self.access_combo.currentData(),
            # Only what differs from the module's default, so it may still change that later.
            "groups": {
                gid: combo.currentData()
                for gid, combo in self.group_combos.items()
                if combo.currentData() != self._defaults[gid]
            },
            "max_events": self.max_events.value(),
            "keywords": words or None,
            "ask_before": self.ask_combo.currentData(),
        }


class AssistantPreferencesPage(QWidget):
    """A module's "AI Assistants" Preferences page: its own settings, kept by the Hub.

    Whether assistants may connect at all, and how, stays in the Hub: the page
    says what the Hub allows and opens its page there.
    """

    def __init__(
        self,
        client: Any,
        plugin_id: str,
        groups: Sequence[Mapping[str, Any]],
        found: Mapping[str, Any],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._client = client
        self._plugin_id = plugin_id
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = BioScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)
        layout.addWidget(HeaderLabel(PAGE_TITLE))
        self.master_label = BioCaptionLabel(_MASTER.get(str(found.get("master")), _MASTER[MASTER_OFF]))
        self.master_label.setObjectName("agent_master")
        layout.addWidget(self.master_label)
        self.hub_button = SecondaryButton("Open in Karcytics…")
        self.hub_button.setObjectName("agent_open_hub")
        self.hub_button.setToolTip("Turn assistants on or off for all of Karcytics, connect one, see what it did")
        self.hub_button.clicked.connect(self._open_hub_page)
        layout.addWidget(self.hub_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.form = AssistantSettingsForm()
        self.form.show_settings(found.get("settings") or {}, groups)
        self.form.changed.connect(self._save)
        layout.addWidget(self.form)
        self.status = BioStatusLabel("")
        self.status.setObjectName("agent_settings_status")
        layout.addWidget(self.status)
        layout.addStretch()

    def _save(self, settings: dict[str, Any]) -> None:
        self._ask_hub(SAVE_SETTINGS, "Not saved: Karcytics didn't answer.", settings=settings)

    def _open_hub_page(self) -> None:
        self._ask_hub(OPEN_HUB_PAGE, "Karcytics didn't answer.")

    def _ask_hub(self, method: str, problem: str, **kwargs: Any) -> None:
        try:
            self._client.call(method, plugin_id=self._plugin_id, **kwargs)
        except Exception as exc:  # the Hub closed or refused: say so, the window stays up
            logger.warning("%s failed: %s", method, exc)
            self.status.setText(problem)
        else:
            self.status.setText("")


def assistant_page(client: Any, plugin_id: str, groups: Sequence[Mapping[str, Any]]) -> AssistantPreferencesPage | None:
    """The module's page; None when it has no assistant tools or the Hub offers none.

    The Hub offers none in learner mode, and one older than this page doesn't know the request.
    """
    if not groups:
        return None
    try:
        found = client.call(GET_SETTINGS, plugin_id=plugin_id)
    except Exception as exc:
        logger.info("No assistant settings from the Hub: %s", exc)
        return None
    if not found or not found.get("available"):
        return None
    return AssistantPreferencesPage(client, plugin_id, groups, found)
