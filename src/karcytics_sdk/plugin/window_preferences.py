"""A module window's Preferences: the dialog, its pages, and the gear that opens it.

Every module gets Theme, then the pages it adds itself (Workspace, with
autosave), then AI Assistants when it has assistant tools.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from PySide6.QtCore import QObject
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QMainWindow, QWidget

from .assistant_settings import PAGE_TITLE, assistant_page
from .components import BioButton
from .theme_fallback import resolve_theme
from .tutorial_overlay import TutorialOverlay
from .ui_preferences import SDKPreferencesDialog, SDKThemePreferencesPage


class WindowPreferences(QObject):
    """Opens the Preferences of the window it belongs to (its parent)."""

    def __init__(self, window: QMainWindow, client: Any) -> None:
        super().__init__(window)
        self._window = window
        self._client = client
        self._plugin_id = ""
        self._assistant_groups: Sequence[Mapping[str, Any]] = ()

    def offer_assistant_page(self, plugin_id: str, groups: Sequence[Mapping[str, Any]]) -> None:
        """The module's assistant tools, in their groups: what the AI Assistants page is about."""
        self._plugin_id, self._assistant_groups = plugin_id, groups

    def open(self) -> None:
        """Show the dialog and wait until it is closed."""
        window, client = self._window, self._client
        dialog = SDKPreferencesDialog(window, client)
        dialog.add_page("Theme", SDKThemePreferencesPage(client, dialog))
        panel: Any = getattr(window, "wizard_panel", None) or window.centralWidget()
        if hasattr(panel, "populate_preferences"):
            panel.populate_preferences(dialog)
        page = assistant_page(client, self._plugin_id, self._assistant_groups)
        if page is not None:
            dialog.add_page(PAGE_TITLE, page)
        _dock_left_if_academy_active(window, dialog)
        dialog.exec()


def _dock_left_if_academy_active(window: QMainWindow, dialog: QWidget) -> None:
    """Opens `dialog` against the window's left edge while an Academy course
    is on screen, instead of centred.

    Centred, it lands exactly where the overlay puts Cyto and the bubble for
    a step with no in-window target — and the overlay (a child of the main
    window) can't draw on top of a separate dialog, so a course walking the
    user through this dialog would be unreadable. Docked left, the course's
    guidance has the rest of the window beside it (see
    AcademyStepDriver._find_in_other_windows).
    """
    if not any(o.isVisible() for o in window.findChildren(TutorialOverlay)):
        return
    dialog.adjustSize()
    frame = window.frameGeometry()
    margin = 40
    x = frame.x() + margin
    y = frame.y() + max(margin, (frame.height() - dialog.height()) // 2)
    dialog.move(x, y)


class PreferencesButton(BioButton):
    """A gear for a module's own toolbar that opens the window's Preferences.

    The same dialog as the menu's Preferences… (Cmd/Ctrl+,), which is easy to
    miss. Off in a window with no Preferences: a module run without the Hub.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("⚙", variant="secondary", parent=parent)
        self.setObjectName("btn_preferences")
        self.setAccessibleName("Preferences")
        self.setToolTip("Preferences: theme, workspace, AI assistants")
        self.clicked.connect(self._on_clicked)

    def _apply_theme_styles(self) -> None:
        colors = resolve_theme()[0]
        self.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {colors.FG_SECONDARY}; border: none;"
            " border-radius: 6px; padding: 4px 10px; font-size: 20px; }"
            f"QPushButton:hover {{ background: {colors.BG_LIGHT}; color: {colors.FG_PRIMARY}; }}"
            f"QPushButton:disabled {{ color: {colors.FG_DISABLED}; }}"
        )

    def _on_clicked(self) -> None:
        preferences = self.window().findChild(WindowPreferences)
        if preferences is not None:
            preferences.open()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.setEnabled(self.window().findChild(WindowPreferences) is not None)
