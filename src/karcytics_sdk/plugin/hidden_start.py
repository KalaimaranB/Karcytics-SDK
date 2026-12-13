"""Starting a module out of sight while the Hub shows its loading screen.

A module blocks its own GUI thread for most of a start (imports, widgets,
first plots), so a loading animation drawn in this process freezes. When the
Hub shows the loading screen itself it sets `HOST_LOADER_ENV`; this process
then builds its window without putting it on screen, says when it is ready
(`panel_data_ready`), and appears on the Hub's `reveal` request.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication, QMainWindow

#: Set by the Hub to the loading window's [x, y, width, height], as JSON.
HOST_LOADER_ENV = "KARCYTICS_HOST_LOADER"

_DIALOG_POLL_MS = 200


class HiddenStart(QObject):
    """Holds `window` off screen until `reveal()`."""

    def __init__(self, window: QMainWindow, geometry: list[int] | None, on_revealed: Callable[[], None]) -> None:
        super().__init__(window)
        self._window = window
        self._on_revealed = on_revealed
        self._hidden = True
        # Laid out and "visible" as far as every widget can tell, so plots get
        # their real size and first render; just never mapped by the OS.
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        if geometry:
            window.setGeometry(*geometry)
        window.show()
        self._dialogs = QTimer(self)
        self._dialogs.setInterval(_DIALOG_POLL_MS)
        self._dialogs.timeout.connect(self._reveal_for_dialog)
        self._dialogs.start()

    @property
    def hidden(self) -> bool:
        return self._hidden

    def reveal(self, geometry: list[int] | None = None, maximized: bool = False) -> None:
        """Put the window on screen, in place of the loading window. Once only."""
        if not self._hidden:
            return
        self._hidden = False
        self._dialogs.stop()
        window = self._window
        window.hide()
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, False)
        if geometry:
            window.setGeometry(*geometry)
        if maximized:
            window.showMaximized()
        else:
            window.show()
        window.raise_()
        window.activateWindow()
        self._on_revealed()

    def _reveal_for_dialog(self) -> None:
        """A question asked while starting blocks the start until it's answered.

        It would sit behind the loading window, so end that and show both.
        """
        dialog = QApplication.activeModalWidget()
        if dialog is None or not dialog.isVisible():
            return
        self.reveal(maximized=True)
        dialog.raise_()
        dialog.activateWindow()


def requested_geometry() -> tuple[bool, list[int] | None]:
    """Whether the Hub asked for a hidden start, and where its loading window is."""
    raw = os.environ.get(HOST_LOADER_ENV)
    if not raw:
        return False, None
    try:
        geometry: Any = json.loads(raw)
    except ValueError:
        return True, None
    if isinstance(geometry, list) and len(geometry) == 4 and all(isinstance(v, int) for v in geometry):  # noqa: PLR2004
        return True, geometry
    return True, None
