"""The challenge panel: a challenge's brief and tasks, floating over the module's own UI.

A challenge only sets the problem (see ``challenges.py``). The panel shows the brief and a card
per task, asking as its checker's ``kind`` needs: options, a number box, nothing for a state check
(the learner works in the module, then presses *Check*), or a file picker. Every answer, hint and
reveal goes to the Academy's ``ChallengeLog`` at once, so closing the panel loses nothing. It can
be dragged by its header or folded to it, so the workspace stays usable. Open one with
``open_challenge``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .challenges import (
    ArtifactCheck,
    Challenge,
    ChallengeLog,
    ChallengeTask,
    CheckResult,
    ChoiceAnswer,
    NumberInBand,
    parse_number,
)
from .dialogs import show_info
from .plugin_theme import theme_manager
from .runtime_services import tutorial_manager

logger = logging.getLogger(__name__)

PANEL_WIDTH = 400
_MARGIN = 16  # from the module panel's edges

_PANEL_QSS = (
    "QFrame#ChallengePanel { background-color: {BG_DARK}; border: 1px solid {BORDER_FOCUS};"
    "  border-radius: 10px; }"
    "QFrame#ChallengePanel QWidget { background: transparent; }"
    "QFrame#ChallengePanel QLabel { color: {FG_PRIMARY}; border: none; }"
    "QFrame#ChallengePanel QLabel#ChallengeTitle { font-weight: bold; font-size: 15px; }"
    "QFrame#ChallengePanel QLabel#ChallengeMeta, QFrame#ChallengePanel QLabel#ChallengeProgress {"
    "  color: {FG_SECONDARY}; font-size: 12px; }"
    "QFrame#ChallengeBanner { background-color: {BG_MEDIUM}; border: 1px solid {ACCENT_SUCCESS};"
    "  border-radius: 8px; }"
    "QFrame#ChallengePanel QLabel#ChallengeBannerText { color: {ACCENT_SUCCESS}; font-weight: bold; }"
    "QFrame#ChallengePanel QPushButton#ChallengeHeaderButton { background: transparent; border: none;"
    "  color: {FG_SECONDARY}; font-size: 16px; padding: 0 6px; }"
    "QFrame#ChallengePanel QPushButton#ChallengeHeaderButton:hover { color: {FG_PRIMARY}; }"
    "QScrollArea { border: none; }"
)
_CARD_QSS = (
    "QFrame#ChallengeTask { background-color: {BG_MEDIUM}; border: 1px solid {BORDER}; border-radius: 8px; }"
    'QFrame#ChallengeTask[state="solved"] { border: 2px solid {ACCENT_SUCCESS}; }'
    "QFrame#ChallengeTask QLabel { color: {FG_PRIMARY}; background: transparent; border: none; }"
    "QFrame#ChallengeTask QRadioButton, QFrame#ChallengeTask QCheckBox { color: {FG_PRIMARY};"
    "  background: transparent; padding: 3px 0; }"
    "QFrame#ChallengeTask QRadioButton::indicator, QFrame#ChallengeTask QCheckBox::indicator {"
    "  width: 12px; height: 12px; border: 1px solid {FG_SECONDARY}; background: {BG_DARK}; }"
    "QFrame#ChallengeTask QRadioButton::indicator { border-radius: 7px; }"
    "QFrame#ChallengeTask QCheckBox::indicator { border-radius: 3px; }"
    "QFrame#ChallengeTask QRadioButton::indicator:checked, QFrame#ChallengeTask QCheckBox::indicator:checked {"
    "  background: {ACCENT_PRIMARY}; border: 1px solid {ACCENT_PRIMARY}; }"
    "QFrame#ChallengeTask QLineEdit { background-color: {BG_DARK}; color: {FG_PRIMARY};"
    "  border: 1px solid {BORDER}; border-radius: 4px; padding: 4px 6px; }"
    "QFrame#ChallengeTask QLineEdit:focus { border: 1px solid {BORDER_FOCUS}; }"
    "QFrame#ChallengeTask QPushButton { background-color: {BG_DARK}; color: {FG_PRIMARY};"
    "  border: 1px solid {BORDER}; border-radius: 6px; padding: 5px 12px; }"
    "QFrame#ChallengeTask QPushButton:hover { border: 1px solid {BORDER_FOCUS}; }"
    "QFrame#ChallengeTask QPushButton#ChallengeCheck { background-color: {ACCENT_PRIMARY}; color: white;"
    "  border: none; font-weight: bold; }"
    "QFrame#ChallengeTask QLabel#ChallengeTaskPrompt { font-weight: bold; }"
    "QFrame#ChallengeTask QLabel#ChallengeHint { color: {FG_SECONDARY}; }"
    "QFrame#ChallengeTask QLabel#ChallengeFeedback { padding: 2px 0; }"
    'QFrame#ChallengeTask QLabel#ChallengeFeedback[state="wrong"] { color: {ACCENT_DANGER}; }'
    'QFrame#ChallengeTask QLabel#ChallengeFeedback[state="correct"] { color: {ACCENT_SUCCESS}; }'
    "QFrame#ChallengeTask QLabel#ChallengeExplanation { color: {FG_SECONDARY};"
    "  border-left: 2px solid {ACCENT_PRIMARY}; padding-left: 8px; }"
)
_STATE_NOTE = "Do this in the workspace, then press Check."
_SOLVED = "Solved."
_CHECK_FAILED = "This check couldn't run. Tell the module's authors if it keeps happening."


def academy_context(panel: QWidget) -> Any:
    """The panel's ``academy_context()``, for a panel that is a PluginBase (others have none)."""
    provider = getattr(panel, "academy_context", None)
    return provider() if callable(provider) else None


@dataclass(frozen=True)
class Workspace:
    """What a check reads: the module's state and its Academy context, read when checking."""

    state: Callable[[], Any] = lambda: None
    context: Callable[[], Any] = lambda: None

    @classmethod
    def of(cls, panel: QWidget) -> Workspace:
        """The workspace of a module panel: its ``state`` and ``academy_context()``."""
        return cls(lambda: getattr(panel, "state", None), lambda: academy_context(panel))


def _repolish(widget: QWidget, state: str) -> None:
    widget.setProperty("state", state)
    style = widget.style()
    if style is not None:  # re-evaluate [state=...] selectors
        style.unpolish(widget)
        style.polish(widget)


def _wrapped(text: str, name: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.RichText)
    return label


class _OptionLabel(QLabel):
    """An option's text, word-wrapped (a radio button's own text never wraps); clicking it picks it."""

    def __init__(self, text: str, option: QAbstractButton) -> None:
        super().__init__(text)
        self.setWordWrap(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.option = option

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self.option.isEnabled():
            self.option.click()
        super().mousePressEvent(event)


def _option_row(option: QAbstractButton, text: str) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(6)
    row.addWidget(option, 0, Qt.AlignmentFlag.AlignTop)
    row.addWidget(_OptionLabel(text, option), 1)
    return row


class TaskCard(QFrame):
    """One task: its prompt, the answer input, Check, hints and the explanation.

    Signals:
        solved: the task was just solved, with its id.
    """

    solved = Signal(str)

    def __init__(
        self,
        challenge: Challenge,
        task: ChallengeTask,
        log: ChallengeLog,
        workspace: Workspace,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ChallengeTask")
        self.challenge = challenge
        self.task = task
        self._log = log
        self._workspace = workspace
        self._picked_file = ""
        self._options: list[QAbstractButton] = []
        self.number_input: QLineEdit | None = None
        self.file_button: QPushButton | None = None
        self.file_label: QLabel | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        layout.addWidget(_wrapped(task.prompt, "ChallengeTaskPrompt"))
        self._build_input(layout)

        self.feedback = _wrapped("", "ChallengeFeedback")
        self.feedback.hide()
        layout.addWidget(self.feedback)
        self.hints_label = _wrapped("", "ChallengeHint")
        self.hints_label.hide()
        layout.addWidget(self.hints_label)
        self.explanation = _wrapped(task.explanation, "ChallengeExplanation")
        self.explanation.hide()
        layout.addWidget(self.explanation)

        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.check_button = QPushButton("Check")
        self.check_button.setObjectName("ChallengeCheck")
        self.check_button.clicked.connect(self.submit)
        self.hint_button = QPushButton("Hint")
        self.hint_button.clicked.connect(self.show_hint)
        self.reveal_button = QPushButton("Show explanation")
        self.reveal_button.clicked.connect(self.reveal)
        for button in (self.check_button, self.hint_button, self.reveal_button):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            buttons.addWidget(button)
        buttons.addStretch()
        layout.addLayout(buttons)

        theme_manager.apply_style(self, _CARD_QSS)
        self.restore()

    # ── Public API ──────────────────────────────────────────────────────

    def answer(self) -> Any:
        """What the learner has entered, in the form the checker takes."""
        checker = self.task.checker
        if isinstance(checker, ChoiceAnswer):
            return [i for i, option in enumerate(self._options) if option.isChecked()]
        if isinstance(checker, NumberInBand) and self.number_input is not None:
            return self.number_input.text()
        if isinstance(checker, ArtifactCheck):
            return self._picked_file
        return None

    def submit(self) -> None:
        """Check the answer (or the workspace) and record the attempt."""
        if self.is_solved:
            return
        missing = self._missing_answer()
        if missing:
            self._show_feedback(missing, "")  # nothing to grade yet: not an attempt
            return
        result = self._run_check()
        self._log.record_attempt(self.challenge, self.task.id, result.ok)
        if result.ok:
            self._show_solved(result.message)
            self.solved.emit(self.task.id)
        else:
            self._show_feedback(result.message, "wrong")
            self._update_buttons()

    def show_hint(self) -> None:
        """Reveal the next hint."""
        self._log.record_hint(self.challenge, self.task.id)
        self._show_hints()
        self._update_buttons()

    def reveal(self) -> None:
        """Show the explanation, once enough wrong attempts allow it; the task stays unsolved."""
        if self._log.reveal(self.challenge, self.task.id):
            self.explanation.setVisible(bool(self.task.explanation))
            self._update_buttons()

    @property
    def is_solved(self) -> bool:
        """Whether the learner has solved this task."""
        return self._log.task(self.challenge.id, self.task.id).solved

    def restore(self) -> None:
        """Show what the log says: hints shown so far, the explanation, the solved state."""
        record = self._log.task(self.challenge.id, self.task.id)
        self._show_hints()
        if record.solved:
            self._show_solved("")
        elif record.revealed:
            self.explanation.setVisible(bool(self.task.explanation))
        self._update_buttons()

    # ── Internals ───────────────────────────────────────────────────────

    def _build_input(self, layout: QVBoxLayout) -> None:
        checker = self.task.checker
        if isinstance(checker, ChoiceAnswer):
            group = QButtonGroup(self)
            group.setExclusive(not checker.multiple)
            if checker.multiple:
                layout.addWidget(_wrapped("Select all that apply.", "ChallengeHint"))
            for i, text in enumerate(checker.choices):
                option: QAbstractButton = QCheckBox() if checker.multiple else QRadioButton()
                option.setObjectName(f"ChallengeOption_{i}")
                group.addButton(option, i)
                self._options.append(option)
                layout.addLayout(_option_row(option, text))
        elif isinstance(checker, NumberInBand):
            row = QHBoxLayout()
            self.number_input = QLineEdit()
            self.number_input.setPlaceholderText("Your answer")
            self.number_input.returnPressed.connect(self.submit)
            row.addWidget(self.number_input, 1)
            if checker.unit:
                row.addWidget(QLabel(checker.unit))
            layout.addLayout(row)
        elif isinstance(checker, ArtifactCheck):
            row = QHBoxLayout()
            self.file_button = QPushButton("Choose file...")
            self.file_button.clicked.connect(self._choose_file)
            self.file_label = QLabel("No file chosen")
            row.addWidget(self.file_button)
            row.addWidget(self.file_label, 1)
            layout.addLayout(row)
        else:
            layout.addWidget(_wrapped(_STATE_NOTE, "ChallengeHint"))

    def _choose_file(self) -> None:
        checker = self.task.checker
        suffixes = checker.suffixes if isinstance(checker, ArtifactCheck) else ()
        pattern = " ".join(f"*{s}" for s in suffixes)
        file_filter = f"Exported files ({pattern})" if pattern else "All files (*)"
        path, _ = QFileDialog.getOpenFileName(self, "Choose the file you exported", "", file_filter)
        if path:
            self.set_file(path)

    def set_file(self, path: str) -> None:
        """Use ``path`` as the artifact answer (what the picker does)."""
        self._picked_file = path
        if self.file_label is not None:
            self.file_label.setText(path.rsplit("/", 1)[-1])

    def _missing_answer(self) -> str:
        """What to ask for when nothing gradable has been entered yet ("" when there is)."""
        checker = self.task.checker
        if isinstance(checker, ChoiceAnswer) and not self.answer():
            return "Pick an option first."
        if isinstance(checker, NumberInBand) and parse_number(self.answer()) is None:
            return "Type a number."
        if isinstance(checker, ArtifactCheck) and not self._picked_file:
            return "Pick the file you exported."
        return ""

    def _run_check(self) -> CheckResult:
        try:
            return self.task.checker.check(self.answer(), self._workspace.state(), self._workspace.context())
        except Exception:  # a module's checker failing must not take the panel down
            logger.exception("challenge %s task %s: the check raised", self.challenge.id, self.task.id)
            return CheckResult(False, _CHECK_FAILED)

    def _show_solved(self, message: str) -> None:
        for option in self._options:
            option.setEnabled(False)
        for widget in (self.number_input, self.file_button):
            if widget is not None:
                widget.setEnabled(False)
        self._show_feedback(f"{_SOLVED} {message}".strip(), "correct")
        self.explanation.setVisible(bool(self.task.explanation))
        _repolish(self, "solved")
        self._update_buttons()

    def _show_hints(self) -> None:
        shown = self._log.task(self.challenge.id, self.task.id).hints
        hints = self.task.hints[:shown]
        self.hints_label.setText("<br>".join(f"Hint {i + 1}: {h}" for i, h in enumerate(hints)))
        self.hints_label.setVisible(bool(hints))

    def _show_feedback(self, text: str, state: str) -> None:
        self.feedback.setText(text)
        self.feedback.setVisible(bool(text))
        _repolish(self.feedback, state)

    def _update_buttons(self) -> None:
        record = self._log.task(self.challenge.id, self.task.id)
        self.check_button.setVisible(not record.solved)
        more_hints = record.hints < len(self.task.hints)
        self.hint_button.setVisible(not record.solved and more_hints)
        self.hint_button.setText("Another hint" if record.hints else "Hint")
        may_reveal = self._log.may_reveal(self.challenge, self.task.id)
        self.reveal_button.setVisible(
            bool(self.task.explanation) and not record.solved and not record.revealed and may_reveal
        )


class ChallengePanel(QFrame):
    """A challenge, floating over the module panel it was opened on.

    Signals:
        completed: every task is solved (fires once, when the last one is), with the challenge id.
        closed: the learner closed the panel.
    """

    completed = Signal(str)
    closed = Signal()

    def __init__(
        self,
        challenge: Challenge,
        log: ChallengeLog,
        workspace: Workspace | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ChallengePanel")
        self.challenge = challenge
        self._log = log
        self._drag_from: QPoint | None = None
        self.collapsed = False
        self.setFixedWidth(PANEL_WIDTH)
        if parent is not None:
            parent.installEventFilter(self)  # follow the module panel's resizes

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 14)
        layout.setSpacing(8)
        self.header = self._build_header()
        layout.addWidget(self.header)

        self.body = QWidget()
        body = QVBoxLayout(self.body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)
        body.addWidget(_wrapped(challenge.brief, "ChallengeBrief"))
        self.progress_label = QLabel()
        self.progress_label.setObjectName("ChallengeProgress")
        body.addWidget(self.progress_label)
        self.banner = self._build_banner()
        body.addWidget(self.banner)

        tasks = QWidget()
        tasks.setObjectName("ChallengeTasks")
        task_layout = QVBoxLayout(tasks)
        task_layout.setContentsMargins(0, 0, 0, 0)
        task_layout.setSpacing(8)
        self.cards: list[TaskCard] = []
        for task in challenge.tasks:
            card = TaskCard(challenge, task, log, workspace or Workspace())
            card.solved.connect(self._on_task_solved)
            self.cards.append(card)
            task_layout.addWidget(card)
        task_layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(tasks)
        scroll.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        body.addWidget(scroll, 1)
        layout.addWidget(self.body, 1)

        theme_manager.apply_style(self, _PANEL_QSS)
        self._update_progress()

    # ── Public API ──────────────────────────────────────────────────────

    def solved_count(self) -> int:
        """How many tasks are solved."""
        return len(self._log.solved_tasks(self.challenge.id) & {t.id for t in self.challenge.tasks})

    def set_collapsed(self, collapsed: bool) -> None:
        """Fold the panel to its header, or open it again."""
        self.collapsed = collapsed
        self.body.setVisible(not collapsed)
        self.collapse_button.setText("+" if collapsed else "\u2013")
        self.collapse_button.setToolTip("Show the challenge" if collapsed else "Fold to the header")
        self.place()

    def place(self) -> None:
        """Size the panel to its parent's height and keep it inside the parent."""
        host = self.parentWidget()
        if host is None:
            self.adjustSize()
            return
        if not self.collapsed:
            self.setFixedHeight(max(200, host.height() - 2 * _MARGIN))
        else:
            self.setFixedHeight(self.header.sizeHint().height() + 24)
        x = min(max(self.x(), _MARGIN), max(_MARGIN, host.width() - self.width() - _MARGIN))
        y = min(max(self.y(), _MARGIN), max(_MARGIN, host.height() - self.height() - _MARGIN))
        self.move(x, y)

    def dock_right(self) -> None:
        """Put the panel at its parent's top right (where it opens)."""
        host = self.parentWidget()
        if host is not None:
            self.move(host.width() - self.width() - _MARGIN, _MARGIN)
        self.place()

    # ── Internals ───────────────────────────────────────────────────────

    def _build_header(self) -> QWidget:
        header = QWidget()
        header.setCursor(Qt.CursorShape.OpenHandCursor)
        row = QHBoxLayout(header)
        row.setContentsMargins(0, 0, 0, 0)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        title = _wrapped(self.challenge.title, "ChallengeTitle")
        titles.addWidget(title)
        meta = [f"Challenge \u00b7 {self.challenge.difficulty.capitalize()}"]
        if self.challenge.estimated_minutes:
            meta.append(f"about {self.challenge.estimated_minutes} min")
        meta_label = QLabel(" \u00b7 ".join(meta))
        meta_label.setObjectName("ChallengeMeta")
        titles.addWidget(meta_label)
        row.addLayout(titles, 1)
        self.collapse_button = QPushButton("\u2013")
        self.collapse_button.setToolTip("Fold to the header")
        self.collapse_button.clicked.connect(lambda: self.set_collapsed(not self.collapsed))
        self.close_button = QPushButton("\u00d7")
        self.close_button.setToolTip("Close (your progress is kept)")
        self.close_button.clicked.connect(self._close)
        for button in (self.collapse_button, self.close_button):
            button.setObjectName("ChallengeHeaderButton")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            row.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
        return header

    def _build_banner(self) -> QFrame:
        banner = QFrame()
        banner.setObjectName("ChallengeBanner")
        row = QVBoxLayout(banner)
        row.setContentsMargins(10, 8, 10, 8)
        text = "Challenge complete."
        if self.challenge.badge_reward:
            text += f" Badge earned: {self.challenge.badge_reward}."
        label = _wrapped(text, "ChallengeBannerText")
        row.addWidget(label)
        banner.setVisible(self._log.solved(self.challenge.id))
        return banner

    def _on_task_solved(self, _task_id: str) -> None:
        self._update_progress()
        if self._log.solved(self.challenge.id) and self.banner.isHidden():
            self.banner.show()
            self.completed.emit(self.challenge.id)

    def _update_progress(self) -> None:
        self.progress_label.setText(f"{self.solved_count()} of {len(self.challenge.tasks)} solved")

    def _close(self) -> None:
        self.hide()
        self.closed.emit()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.place()
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.header.geometry().contains(event.position().toPoint()):
            self._drag_from = event.globalPosition().toPoint() - self.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_from is not None:
            self.move(event.globalPosition().toPoint() - self._drag_from)
            self.place()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_from = None
        super().mouseReleaseEvent(event)


def show_challenge(panel: QWidget, challenge_id: str) -> ChallengePanel | None:
    """Show a registered challenge over ``panel``, picking up the learner's saved progress.

    A module whose challenge needs set-up (a workflow, the data loaded) does that in its
    ``start_academy_challenge`` hook and then calls this. One challenge panel per module panel:
    opening another closes the first.
    """
    log: ChallengeLog = tutorial_manager.challenges
    challenge = log.get(challenge_id)
    if challenge is None:
        show_info(panel, "Karcytics Academy", "That challenge isn't available in this module.")
        return None
    for existing in panel.findChildren(ChallengePanel):
        if existing.challenge.id == challenge_id:
            existing.show()
            existing.raise_()
            return existing
        existing.hide()
        existing.setParent(None)
        existing.deleteLater()
    challenge_panel = ChallengePanel(challenge, log, Workspace.of(panel), parent=panel)
    challenge_panel.dock_right()
    challenge_panel.show()
    challenge_panel.raise_()
    return challenge_panel


def open_challenge(panel: QWidget, challenge_id: str) -> None:
    """Start a challenge: through the panel's ``start_academy_challenge`` hook when it has one
    (the module sets up the workspace, then calls ``show_challenge``), otherwise straight away.
    """
    starter = getattr(panel, "start_academy_challenge", None)
    if callable(starter):
        starter(challenge_id)
    else:
        show_challenge(panel, challenge_id)
