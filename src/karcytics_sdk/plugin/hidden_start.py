"""Starting a module out of sight while the Hub shows its loading screen.

A module blocks its own GUI thread for most of a start (imports, widgets,
first plots), so a loading animation drawn in this process freezes. When the
Hub shows the loading screen itself it sets `HOST_LOADER_ENV`; this process
then builds its window without putting it on screen, says when it is ready
(`panel_data_ready`), and appears on the Hub's `reveal` request.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRect, Qt, QTimer
from PySide6.QtWidgets import QApplication, QMainWindow

#: Set by the Hub to the loading window's [x, y, width, height], as JSON.
HOST_LOADER_ENV = "KARCYTICS_HOST_LOADER"

_DIALOG_POLL_MS = 200
_TITLE_BAR_SLACK = 12  # px two apps' title bars can differ by
_GEOMETRY_VALUES = 4  # x, y, width, height

logger = logging.getLogger(__name__)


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
            _place(window, geometry)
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
            _place(window, geometry)
        _appear_at_once(window)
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


def _place(window: QMainWindow, geometry: list[int]) -> None:
    """Put `window` exactly where the loading window is, even while it is hidden."""
    window.winId()  # the OS window has to exist to know its title bar's height
    handle = window.windowHandle()
    screen = QApplication.screenAt(QRect(*geometry).center()) or window.screen()
    place = match_frame(QRect(*geometry), handle.frameMargins().top(), screen.availableGeometry().top())
    window.setGeometry(place)
    # Qt doesn't move the OS window of a hidden one. Left at the screen's corner it would
    # sit under a Mac's camera notch, and the contents would be laid out below that, then
    # jump up once on screen.
    handle.setGeometry(place)


def match_frame(contents: QRect, title_bar: int, screen_top: int) -> QRect:
    """`contents` of the loading window, adjusted for this window's own title bar.

    The Hub's title bar can be a few pixels taller or shorter than this process's (macOS
    picks it by how each Python was built). A window filling the screen keeps doing so.
    """
    gap = contents.top() - title_bar - screen_top
    if gap and abs(gap) <= _TITLE_BAR_SLACK:
        return contents.adjusted(0, -gap, 0, 0)
    return contents


def _appear_at_once(window: QMainWindow) -> None:
    """Skip macOS's opening effect, which starts the window smaller and grows it."""
    if sys.platform != "darwin" or QApplication.platformName() != "cocoa":
        return
    try:
        import objc
        from AppKit import NSWindowAnimationBehaviorNone

        view = objc.objc_object(c_void_p=int(window.winId()))
        view.window().setAnimationBehavior_(NSWindowAnimationBehaviorNone)
    except Exception:
        logger.debug("Could not turn off the window's opening effect.", exc_info=True)


def requested_geometry() -> tuple[bool, list[int] | None]:
    """Whether the Hub asked for a hidden start, and where its loading window is."""
    raw = os.environ.get(HOST_LOADER_ENV)
    if not raw:
        return False, None
    try:
        geometry: Any = json.loads(raw)
    except ValueError:
        return True, None
    if isinstance(geometry, list) and len(geometry) == _GEOMETRY_VALUES and all(isinstance(v, int) for v in geometry):
        return True, geometry
    return True, None
