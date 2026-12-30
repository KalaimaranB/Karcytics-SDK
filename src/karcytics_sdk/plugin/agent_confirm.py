"""The bar a module's window shows when an assistant asks to change something.

"The assistant wants to delete CD4+ and its 3 sub-populations. [Allow] [Deny]".
The assistant's call waits for the answer (the window keeps working while it
does, like a modal dialog), and the request is refused after `timeout_s`
seconds, well inside the Hub's call timeout.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from .plugin_theme import Colors

Confirmer = Callable[[str], bool]
DEFAULT_TIMEOUT_S = 60


class AgentConfirmBar(QFrame):
    """A one-line question across the top of a window, with Allow and Deny."""

    def __init__(self, parent: QWidget, question: str, timeout_s: int) -> None:
        super().__init__(parent)
        self.setObjectName("AgentConfirmBar")
        self.allowed = False
        self._left = timeout_s
        self.setStyleSheet(
            f"#AgentConfirmBar {{ background: {Colors.BG_MEDIUM}; border: 1px solid {Colors.ACCENT_PRIMARY};"
            " border-radius: 8px; }"
            f"#AgentConfirmBar QLabel {{ color: {Colors.FG_PRIMARY}; }}"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 8, 8)
        self.question = QLabel(f"🤖 {question}")
        # Names in the question come from files and from the assistant: never read them as HTML.
        self.question.setTextFormat(Qt.TextFormat.PlainText)
        self.question.setWordWrap(True)
        self.question.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.countdown = QLabel()
        self.allow_button = QPushButton("Allow")
        self.deny_button = QPushButton("Deny")
        self.allow_button.setDefault(True)
        layout.addWidget(self.question, 1)
        layout.addWidget(self.countdown)
        layout.addWidget(self.allow_button)
        layout.addWidget(self.deny_button)
        self.tick()

    def tick(self) -> None:
        self.countdown.setText(f"{self._left} s")
        self._left -= 1

    def place(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        width = min(parent.width() - 32, 760)
        self.setFixedWidth(max(width, 320))
        self.adjustSize()
        self.move((parent.width() - self.width()) // 2, 12)
        self.raise_()


def ask_in_window(window: QWidget, question: str, timeout_s: int = DEFAULT_TIMEOUT_S) -> bool:
    """Show the bar on `window` and wait for Allow, Deny or the timeout (refused)."""
    bar = AgentConfirmBar(window, question, timeout_s)
    loop = QEventLoop()
    ticker = QTimer(bar)
    ticker.setInterval(1000)
    deadline = QTimer(bar)
    deadline.setSingleShot(True)

    def answer(allowed: bool) -> None:
        bar.allowed = allowed
        loop.quit()

    bar.allow_button.clicked.connect(lambda: answer(True))
    bar.deny_button.clicked.connect(lambda: answer(False))
    deadline.timeout.connect(lambda: answer(False))
    ticker.timeout.connect(bar.tick)
    bar.place()
    bar.show()
    window.raise_()
    window.activateWindow()
    ticker.start()
    deadline.start(timeout_s * 1000)
    try:
        loop.exec()
    finally:
        ticker.stop()
        deadline.stop()
        bar.hide()
        bar.deleteLater()
    return bar.allowed


def window_confirmer(window: QWidget, timeout_s: int = DEFAULT_TIMEOUT_S) -> Confirmer:
    """A confirmer that asks in `window`; what `ui_daemon_runtime` gives the actions."""
    return lambda question: ask_in_window(window, question, timeout_s)


__all__ = ["DEFAULT_TIMEOUT_S", "AgentConfirmBar", "Confirmer", "ask_in_window", "window_confirmer"]
