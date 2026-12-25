"""The course catalog's extras: a card per challenge, and where each course sits on a roadmap.

Kept out of ``academy_window.py`` (the catalog's window, background and course cards). A challenge
card shows the title, difficulty, time and how many tasks are solved, with Start or Continue. A
course card gets a small tag naming its roadmap track ("Spectral track \u00b7 B2"), from the
roadmaps the module's panel offers through its ``academy_roadmaps()`` hook.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..academy.roadmaps import Roadmap
from .challenges import Challenge, ChallengeLog
from .plugin_theme import theme_manager

_CARD_QSS = (
    "QFrame#ChallengeCard { background-color: {BG_DARK}; border: 1px solid {BORDER}; border-radius: 12px; }"
    "QFrame#ChallengeCard:hover { border: 1px solid {BORDER_FOCUS}; }"
    'QFrame#ChallengeCard[state="solved"] { border: 1px solid {ACCENT_SUCCESS}; }'
    "QFrame#ChallengeCard QLabel { background: transparent; border: none; color: {FG_PRIMARY}; }"
    "QLabel#ChallengeCardTitle { font-weight: bold; font-size: 15px; }"
    "QLabel#ChallengeCardMeta { color: {FG_SECONDARY}; font-size: 12px; }"
    "QLabel#ChallengeCardDescription { color: {FG_SECONDARY}; }"
    "QPushButton#ChallengeCardButton { background-color: {ACCENT_PRIMARY}; color: white; border: none;"
    "  border-radius: 6px; padding: 8px 20px; font-weight: bold; }"
)
_HEADING_QSS = "color: {FG_PRIMARY}; font-size: 16px; font-weight: bold; padding-top: 10px;"
TAG_QSS = (
    "color: {ACCENT_PRIMARY}; border: 1px solid {ACCENT_PRIMARY}; border-radius: 8px;"
    " padding: 2px 8px; font-size: 11px; font-weight: bold; background: transparent;"
)


def track_tags(roadmaps: Iterable[Roadmap]) -> dict[str, str]:
    """Course or challenge id -> its place on a roadmap, e.g. "Spectral track \u00b7 B2".

    The first roadmap to list an id wins, so a module's main roadmap should come first.
    """
    tags: dict[str, str] = {}
    for roadmap in roadmaps:
        for stage in roadmap.stages:
            for node in stage.nodes:
                label = " \u00b7 ".join(part for part in (stage.title, node.code) if part)
                tags.setdefault(node.id, label)
    return tags


def challenge_progress(log: ChallengeLog, challenge: Challenge) -> tuple[int, int]:
    """(tasks solved, tasks) for a card."""
    solved = log.solved_tasks(challenge.id) & {t.id for t in challenge.tasks}
    return len(solved), len(challenge.tasks)


def challenge_card(challenge: Challenge, log: ChallengeLog, on_open: Callable[[str], None], tag: str = "") -> QFrame:
    """A catalog card for one challenge: Start, Continue or Revisit opens it."""
    card = QFrame()
    card.setObjectName("ChallengeCard")
    row = QHBoxLayout(card)
    row.setContentsMargins(20, 16, 20, 16)
    row.setSpacing(16)

    info = QVBoxLayout()
    info.setSpacing(4)
    title = QLabel(challenge.title)
    title.setObjectName("ChallengeCardTitle")
    info.addWidget(title)
    solved, total = challenge_progress(log, challenge)
    meta = [f"Challenge \u00b7 {challenge.difficulty.capitalize()}"]
    if challenge.estimated_minutes:
        meta.append(f"about {challenge.estimated_minutes} min")
    meta.append(f"{solved} of {total} solved")
    if tag:
        meta.append(tag)
    meta_label = QLabel(" \u00b7 ".join(meta))
    meta_label.setObjectName("ChallengeCardMeta")
    info.addWidget(meta_label)
    if challenge.description:
        description = QLabel(challenge.description)
        description.setObjectName("ChallengeCardDescription")
        description.setWordWrap(True)
        info.addWidget(description)
    row.addLayout(info, 1)

    done = log.solved(challenge.id)
    label = "Revisit" if done else "Continue" if log.started(challenge.id) else "Start"
    button = QPushButton(label)
    button.setObjectName("ChallengeCardButton")
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(lambda: on_open(challenge.id))
    row.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)

    card.setProperty("state", "solved" if done else "")
    theme_manager.apply_style(card, _CARD_QSS)
    return card


def challenge_section(
    log: ChallengeLog,
    module_id: str,
    on_open: Callable[[str], None],
    tags: dict[str, str] | None = None,
) -> QWidget | None:
    """The catalog's "Challenges" heading and cards, or None when the module has none."""
    challenges = log.for_module(module_id)
    if not challenges:
        return None
    section = QWidget()
    layout = QVBoxLayout(section)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(12)
    heading = QLabel("Challenges")
    theme_manager.apply_style(heading, _HEADING_QSS)
    layout.addWidget(heading)
    for challenge in challenges:
        layout.addWidget(challenge_card(challenge, log, on_open, (tags or {}).get(challenge.id, "")))
    return section


def track_tag_label(tag: str) -> QLabel:
    """The small tag beside a course's title."""
    label = QLabel(tag)
    label.setObjectName("AcademyTrackTag")
    theme_manager.apply_style(label, TAG_QSS)
    return label
