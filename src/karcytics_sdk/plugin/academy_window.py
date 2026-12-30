"""AcademyCatalogWindow — the Course Hub dialog for a plugin's own Academy.

Ported from the Hub's original global `AcademyWindow` (course cards over an
animated particle-network background, progress pills, earned badges) to the
isolated-plugin world:

  - No global multi-module view — each plugin only ever sees its own courses,
    registered on its own process-local `AcademyManager`
    (`runtime_services.tutorial_manager`) — so this dialog is always scoped
    to exactly one `module_id`, with no "Enter Module to Start" disabled
    state (that only existed for courses belonging to a module other than
    the one currently open).
  - No `core_intro` registration or special-cased course ID — that course
    belongs to the Hub, not any plugin.
  - Course launching is a callback (`on_start_course`) rather than calling
    `tutorial_manager.start_course()` directly — that method only emits
    `ACADEMY_COURSE_PREPARE_PROJECT` and expects a listener to call
    `start_course_confirmed()` back, which relied on the Hub's own
    always-on event loop. An isolated plugin's `RemoteEventBus.subscribe()`
    is a documented no-op, so nothing would ever receive that event; see
    `academy_driver.open_academy()`, which owns starting the course and
    showing the `TutorialOverlay` the same way its Help > Academy entry
    point already does.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Iterable
from typing import Any

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QGuiApplication, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..academy.roadmaps import Roadmap
from .academy_challenge_cards import challenge_section, track_tag_label, track_tags
from .academy_map_page import ListOrMap
from .plugin_theme import Colors, Fonts, theme_manager

_COURSE_COMPLETE_PROGRESS = 100.0


def _hex_to_rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    if len(h) == 6:
        return f"rgba({int(h[0:2], 16)}, {int(h[2:4], 16)}, {int(h[4:6], 16)}, {alpha})"
    return hex_color


class _Particle:
    def __init__(self, w: float, h: float) -> None:
        self.x = random.uniform(0, w)
        self.y = random.uniform(0, h)
        self.vx = random.uniform(-0.5, 0.5)
        self.vy = random.uniform(-0.5, 0.5)
        self.radius = random.uniform(1.5, 3.5)

    def update(self, w: float, h: float) -> None:
        self.x += self.vx
        self.y += self.vy
        if self.x < 0 or self.x > w:
            self.vx *= -1
        if self.y < 0 or self.y > h:
            self.vy *= -1


class AcademyCatalogWindow(QDialog):
    """The Course Hub for one plugin's own registered Academy courses.

    Shows a card per course (title, description, progress pill, earned-badge
    pill, Start/Review + Reset buttons) over an animated particle-network
    background, plus any badges this plugin's `AcademyManager` has already
    awarded. `on_start_course(course_id)` fires when the user picks a course
    — the caller owns actually starting it and showing the `TutorialOverlay`,
    so this dialog stays a pure picker with no knowledge of overlay wiring.
    """

    def __init__(
        self,
        tutorial_manager: Any,
        module_id: str,
        on_start_course: Callable[[str], None],
        parent: QWidget | None = None,
        on_resume_course: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.tutorial_manager = tutorial_manager
        self.module_id = module_id
        self._on_start_course = on_start_course
        self._on_resume_course = on_resume_course  # (course_id, AcademyManager.get_in_progress())
        self._on_open_challenge: Callable[[str], None] | None = None  # see offer_challenges()
        self._tags: dict[str, str] = {}  # course id -> "Spectral track · B2", see set_roadmaps()

        self.setWindowTitle(f"Karcytics Academy - {module_id.replace('_', ' ').title()} Courses")
        self.setMinimumSize(800, 500)

        # 75 % of the screen (at most 1200 × 850), so cards are never clipped on first show.
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            init_w = min(max(900, int(avail.width() * 0.75)), 1200)
            init_h = min(max(600, int(avail.height() * 0.75)), 850)
            self.resize(init_w, init_h)
        # No stylesheet background — paintEvent below draws the particles.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self.particles = [_Particle(800, 500) for _ in range(40)]
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._animate_particles)
        self._timer.start(30)  # ~33 fps

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 30, 30, 20)
        layout.setSpacing(20)

        self.scroll_area = QScrollArea()  # not 'scroll': that is QWidget.scroll()
        self.body = ListOrMap(self.scroll_area, module_id, self._open_station)  # List / Map
        layout.addLayout(self._build_header())

        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        theme_manager.apply_style(self.scroll_area, "QScrollArea { background: transparent; }")

        self.scroll_content = QWidget()
        theme_manager.apply_style(self.scroll_content, "background: transparent;")
        self.cards_layout = QVBoxLayout(self.scroll_content)
        self.cards_layout.setContentsMargins(10, 10, 10, 10)
        self.cards_layout.setSpacing(20)
        self.scroll_area.setWidget(self.scroll_content)
        layout.addWidget(self.body.pages, 1)

        btn_layout = QHBoxLayout()
        # The character only — courses, the bubble and spotlights run the
        # same either way. Persisted per plugin by the AcademyManager.
        self.show_character_check = QCheckBox("Show Cyto character during courses")
        self.show_character_check.setObjectName("AcademyShowCharacterCheck")
        self.show_character_check.setCursor(Qt.CursorShape.PointingHandCursor)
        self.show_character_check.setToolTip(
            "Turn off to hide Cyto himself. Course steps and instructions still appear."
        )
        self.show_character_check.setChecked(bool(getattr(tutorial_manager, "show_character", True)))
        self.show_character_check.toggled.connect(self._on_show_character_toggled)
        # A manager without the setting (an older Hub-side one) can't honour it.
        self.show_character_check.setVisible(hasattr(tutorial_manager, "set_show_character"))
        btn_layout.addWidget(self.show_character_check)
        btn_layout.addStretch()
        self.close_btn = QPushButton("Close")
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.clicked.connect(self.accept)
        btn_layout.addWidget(self.close_btn)
        layout.addLayout(btn_layout)

        self._apply_styles()
        theme_manager.theme_changed.connect(self._apply_styles)

    def _build_header(self) -> QHBoxLayout:
        """The title and its line, and the List / Map switch on the right."""
        header_layout = QHBoxLayout()
        self.header = QLabel("Available Courses")
        self.header_desc = QLabel("Master the techniques of bio analysis.")
        header_vbox = QVBoxLayout()
        header_vbox.addWidget(self.header)
        header_vbox.addWidget(self.header_desc)
        header_layout.addLayout(header_vbox)
        header_layout.addStretch()
        header_layout.addWidget(self.body.switch, 0, Qt.AlignmentFlag.AlignBottom)
        return header_layout

    def _apply_styles(self) -> None:
        self.body.switch.apply_styles()
        theme_manager.apply_style(
            self.header,
            f"color: {Colors.ACCENT_PRIMARY}; font-size: {Fonts.SIZE_XLARGE}px;"
            f" font-weight: bold; background: transparent;",
        )
        theme_manager.apply_style(
            self.header_desc,
            f"color: {Colors.FG_SECONDARY}; font-size: {Fonts.SIZE_NORMAL}px; background: transparent;",
        )
        theme_manager.apply_style(
            self.show_character_check,
            f"QCheckBox {{ color: {Colors.FG_SECONDARY}; font-size: {Fonts.SIZE_NORMAL}px;"
            f" background: transparent; spacing: 8px; }}",
        )
        theme_manager.apply_style(
            self.close_btn,
            f"""
            QPushButton {{
                background-color: {Colors.BG_MEDIUM};
                color: {Colors.FG_PRIMARY};
                border: 1px solid {Colors.BORDER};
                border-radius: 6px;
                padding: 8px 24px;
                font-size: {Fonts.SIZE_NORMAL}px;
            }}
            QPushButton:hover {{
                background-color: {Colors.BG_LIGHT};
                border: 1px solid {Colors.BORDER_FOCUS};
            }}
            """,
        )
        self._populate_courses()

    def _on_show_character_toggled(self, checked: bool) -> None:
        self.tutorial_manager.set_show_character(checked)

    def _animate_particles(self) -> None:
        w, h = self.width(), self.height()
        for p in self.particles:
            p.update(w, h)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        """Render the dialog background with connected, colored particles."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(Colors.BG_DARKEST))

        max_dist = 120
        pen = QPen(QColor(Colors.DNA_PRIMARY))
        for i, p1 in enumerate(self.particles):
            for p2 in self.particles[i + 1 :]:
                dist = math.hypot(p1.x - p2.x, p1.y - p2.y)
                if dist < max_dist:
                    opacity = 1.0 - (dist / max_dist)
                    c = QColor(Colors.DNA_PRIMARY)
                    c.setAlphaF(opacity * 0.4)
                    pen.setColor(c)
                    pen.setWidthF(1.5)
                    painter.setPen(pen)
                    painter.drawLine(QPointF(p1.x, p1.y), QPointF(p2.x, p2.y))

        painter.setPen(Qt.PenStyle.NoPen)
        for i, p in enumerate(self.particles):
            c = QColor(Colors.DNA_PRIMARY) if i % 2 == 0 else QColor(Colors.DNA_SECONDARY)
            c.setAlpha(150)
            painter.setBrush(QBrush(c))
            painter.drawEllipse(QPointF(p.x, p.y), p.radius, p.radius)

    def _populate_courses(self) -> None:
        while self.cards_layout.count():
            item = self.cards_layout.takeAt(0)
            if item is not None and (widget := item.widget()) is not None:
                # Off screen now: the catalog runs in exec()'s own event loop, which doesn't
                # process a deferred delete posted outside it, so the old card would stay drawn
                # under the new one until the window closed.
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

        challenges = getattr(self.tutorial_manager, "challenges", None)
        self._add_badges([*getattr(self.tutorial_manager, "badges", []), *(challenges.badges() if challenges else [])])

        courses = self.tutorial_manager.get_courses_for_module(self.module_id)
        if not courses:
            lbl = QLabel("No courses implemented yet. Check back soon!")
            theme_manager.apply_style(
                lbl,
                f"color: {Colors.FG_SECONDARY}; font-size: {Fonts.SIZE_LARGE}px; font-weight: bold;",
            )
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.cards_layout.addWidget(lbl)
        else:
            for course in courses:
                self.cards_layout.addWidget(self._create_course_card(course))
        if challenges is not None and self._on_open_challenge is not None:
            section = challenge_section(challenges, self.module_id, self._open_challenge, self._tags)
            if section is not None:
                self.cards_layout.addWidget(section)

        self.cards_layout.addStretch()

    def set_roadmaps(self, roadmaps: Iterable[Roadmap]) -> None:
        """Tag each course card with its place on these roadmaps ("Spectral track · B2"), and offer
        them as a map (the List / Map switch), which the catalog then opens on.
        """
        roadmaps = list(roadmaps)
        self._tags = track_tags(roadmaps)
        self._populate_courses()
        self.body.set_roadmaps(roadmaps)

    def _open_station(self, kind: str, node_id: str) -> None:
        """A station's button on the map: open its challenge, or continue or start its course."""
        if kind == "challenge":
            self._open_challenge(node_id)
        else:
            self._resume_course(node_id)  # starts it when there is nothing to resume

    def offer_challenges(self, on_open: Callable[[str], None]) -> None:
        """Show the module's challenges; a card's Start/Continue closes the catalog and calls ``on_open``."""
        self._on_open_challenge = on_open
        self._populate_courses()

    def _add_badges(self, badges: list[Any]) -> None:
        if not badges:
            return
        badges_lbl = QLabel("🏆 Earned Badges")
        theme_manager.apply_style(
            badges_lbl,
            f"color: {Colors.ACCENT_WARNING}; font-size: {Fonts.SIZE_LARGE}px; font-weight: bold; padding-top: 10px;",
        )
        self.cards_layout.addWidget(badges_lbl)

        badges_container = QWidget()
        badges_layout = QHBoxLayout(badges_container)
        badges_layout.setContentsMargins(0, 0, 0, 0)
        badges_layout.setSpacing(10)

        # Use a set to avoid duplicates if any.
        unique_badges = set()
        for b in badges:
            if isinstance(b, dict):
                icon = b.get("icon", "🏅")
                label = b.get("label", b.get("id", "Badge"))
                unique_badges.add(f"{icon} {label}")
            else:
                unique_badges.add(str(b))

        for b_text in sorted(unique_badges):
            b_lbl = QLabel(b_text)
            theme_manager.apply_style(
                b_lbl,
                f"background-color: {Colors.BG_DARK}; color: {Colors.FG_PRIMARY};"
                f" border: 1px solid {Colors.ACCENT_WARNING}; border-radius: 8px;"
                f" padding: 8px 16px; font-size: {Fonts.SIZE_NORMAL}px; font-weight: bold;",
            )
            badges_layout.addWidget(b_lbl)
        badges_layout.addStretch()
        self.cards_layout.addWidget(badges_container)
        self.cards_layout.addSpacing(20)

    def _course_title(self, course: Any) -> QWidget:
        title = QLabel(course.title)
        theme_manager.apply_style(
            title,
            f"color: {Colors.FG_PRIMARY}; font-size: {Fonts.SIZE_LARGE}px; font-weight: bold; background: transparent;",
        )
        tag = self._tags.get(course.id)
        if not tag:
            return title
        row = QWidget()
        theme_manager.apply_style(row, "background: transparent;")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(title)
        layout.addWidget(track_tag_label(tag))
        layout.addStretch()
        return row

    def _create_course_card(self, course: Any) -> QWidget:
        card = QFrame()
        card.setObjectName("CourseCard")
        bg_dark_rgba = _hex_to_rgba(Colors.BG_DARK, 0.85)
        bg_medium_rgba = _hex_to_rgba(Colors.BG_MEDIUM, 0.95)
        theme_manager.apply_style(
            card,
            f"""
            QFrame#CourseCard {{
                background-color: {bg_dark_rgba};
                border: 1px solid {Colors.BORDER};
                border-radius: 12px;
            }}
            QFrame#CourseCard:hover {{
                border: 1px solid {Colors.BORDER_FOCUS};
                background-color: {bg_medium_rgba};
            }}
            """,
        )

        layout = QHBoxLayout(card)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(20)

        info_layout = QVBoxLayout()
        info_layout.setSpacing(8)

        info_layout.addWidget(self._course_title(course))

        if getattr(course, "description", None):
            desc = QLabel(course.description)
            theme_manager.apply_style(
                desc,
                f"color: {Colors.FG_SECONDARY}; font-size: {Fonts.SIZE_NORMAL}px; background: transparent;",
            )
            desc.setWordWrap(True)
            info_layout.addWidget(desc)

        progress = self.tutorial_manager.get_progress(course.id)
        attempt_exists = self._resumable_attempt(course.id) is not None
        status_layout = QHBoxLayout()
        status_layout.setSpacing(12)

        status_pill = QLabel()
        if progress >= _COURSE_COMPLETE_PROGRESS:
            status_pill.setText(" COMPLETED ")
            success_rgba = _hex_to_rgba(Colors.ACCENT_SUCCESS, 0.2)
            theme_manager.apply_style(
                status_pill,
                f"background-color: {success_rgba}; color: {Colors.ACCENT_SUCCESS};"
                f" border: 1px solid {Colors.ACCENT_SUCCESS}; border-radius: 10px;"
                f" padding: 4px 8px; font-size: {Fonts.SIZE_SMALL}px; font-weight: bold;",
            )
        else:
            status_pill.setText(" IN PROGRESS " if progress > 0 or attempt_exists else " NOT STARTED ")
            secondary_rgba = _hex_to_rgba(Colors.FG_SECONDARY, 0.1)
            theme_manager.apply_style(
                status_pill,
                f"background-color: {secondary_rgba}; color: {Colors.FG_SECONDARY};"
                f" border: 1px solid {Colors.BORDER}; border-radius: 10px;"
                f" padding: 4px 8px; font-size: {Fonts.SIZE_SMALL}px; font-weight: bold;",
            )
        status_layout.addWidget(status_pill)

        if progress >= _COURSE_COMPLETE_PROGRESS and getattr(course, "badge_reward", None):
            badge = QLabel(f" AWARD: {course.badge_reward} ")
            warning_rgba = _hex_to_rgba(Colors.ACCENT_WARNING, 0.15)
            theme_manager.apply_style(
                badge,
                f"background-color: {warning_rgba}; color: {Colors.ACCENT_WARNING};"
                f" border: 1px solid {Colors.ACCENT_WARNING}; border-radius: 10px;"
                f" padding: 4px 8px; font-size: {Fonts.SIZE_SMALL}px; font-weight: bold;",
            )
            status_layout.addWidget(badge)

        status_layout.addStretch()
        info_layout.addLayout(status_layout)

        attempt = self._resumable_attempt(course.id)
        if attempt is not None:
            info_layout.addWidget(self._attempt_progress(attempt))
        layout.addLayout(info_layout, stretch=1)

        action_layout = QVBoxLayout()
        action_layout.setSpacing(10)
        action_layout.addStretch()

        action_btn = QPushButton("Start Course" if progress < _COURSE_COMPLETE_PROGRESS else "Review Course")
        action_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        if progress < _COURSE_COMPLETE_PROGRESS:
            success_hover_rgba = _hex_to_rgba(Colors.ACCENT_SUCCESS, 0.8)
            theme_manager.apply_style(
                action_btn,
                f"""
                QPushButton {{
                    background-color: {Colors.ACCENT_SUCCESS};
                    color: white;
                    border: none;
                    border-radius: 6px;
                    padding: 10px 24px;
                    font-size: {Fonts.SIZE_NORMAL}px;
                    font-weight: bold;
                }}
                QPushButton:hover {{ background-color: {success_hover_rgba}; }}
                """,
            )
        else:
            theme_manager.apply_style(
                action_btn,
                f"""
                QPushButton {{
                    background-color: {Colors.BG_MEDIUM};
                    color: {Colors.FG_PRIMARY};
                    border: 1px solid {Colors.BORDER_FOCUS};
                    border-radius: 6px;
                    padding: 10px 24px;
                    font-size: {Fonts.SIZE_NORMAL}px;
                    font-weight: bold;
                }}
                QPushButton:hover {{ background-color: {Colors.BORDER_FOCUS}; color: #ffffff; }}
                """,
            )

        if attempt_exists:
            # The primary action continues the latest attempt; starting
            # over stays one click away.
            action_btn.setText("Resume Course")
            action_btn.clicked.connect(lambda _, cid=course.id: self._resume_course(cid))
            action_layout.addWidget(action_btn)
            restart_btn = QPushButton("Start New Attempt")
            restart_btn.setObjectName("AcademyStartNewAttemptButton")
            restart_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            restart_btn.setFlat(True)
            theme_manager.apply_style(
                restart_btn,
                f"QPushButton {{ background: transparent; color: {Colors.FG_SECONDARY}; border: none;"
                f" font-size: {Fonts.SIZE_SMALL}px; text-decoration: underline; }}",
            )
            restart_btn.clicked.connect(lambda _, cid=course.id: self._start_course(cid))
            action_layout.addWidget(restart_btn, alignment=Qt.AlignmentFlag.AlignRight)
        else:
            action_btn.clicked.connect(lambda _, cid=course.id: self._start_course(cid))
            action_layout.addWidget(action_btn)

        if progress >= _COURSE_COMPLETE_PROGRESS:
            reset_btn = QPushButton("Reset Progress")
            reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            danger_rgba = _hex_to_rgba(Colors.ACCENT_DANGER, 0.1)
            theme_manager.apply_style(
                reset_btn,
                f"""
                QPushButton {{
                    background-color: transparent;
                    color: {Colors.ACCENT_DANGER};
                    border: 1px solid {Colors.ACCENT_DANGER};
                    border-radius: 4px;
                    padding: 4px 10px;
                    font-size: {Fonts.SIZE_SMALL}px;
                }}
                QPushButton:hover {{ background-color: {danger_rgba}; }}
                """,
            )
            reset_btn.clicked.connect(lambda _, cid=course.id: self._reset_course(cid))
            action_layout.addWidget(reset_btn, alignment=Qt.AlignmentFlag.AlignRight)

        action_layout.addStretch()
        layout.addLayout(action_layout)
        return card

    def _resumable_attempt(self, course_id: str) -> dict[str, Any] | None:
        """The latest unfinished attempt, when this catalog can resume it."""
        if self._on_resume_course is None:
            return None
        get_attempt = getattr(self.tutorial_manager, "get_in_progress", None)
        return get_attempt(course_id) if callable(get_attempt) else None

    def _attempt_progress(self, attempt: dict[str, Any]) -> QWidget:
        """A progress bar, "Step N of M" and where the attempt is saved."""
        box = QWidget()
        box.setObjectName("AcademyAttemptProgress")
        theme_manager.apply_style(box, "background: transparent;")
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 4, 0, 0)
        col.setSpacing(4)

        number, total = attempt.get("step_number", 0), attempt.get("step_total", 0)
        bar = QProgressBar()
        bar.setTextVisible(False)
        bar.setFixedHeight(6)
        bar.setMaximum(max(total, 1))
        bar.setValue(min(number, max(total, 1)))
        theme_manager.apply_style(
            bar,
            f"QProgressBar {{ background: {Colors.BG_MEDIUM}; border: none; border-radius: 3px; }}"
            f"QProgressBar::chunk {{ background: {Colors.ACCENT_PRIMARY}; border-radius: 3px; }}",
        )
        col.addWidget(bar)

        where = attempt.get("workflow_name") or attempt.get("workflow")
        text = f"Step {number} of {total}" if total else "Started"
        if where:
            text += f"  ·  saved in “{where}”"
        label = QLabel(text)
        label.setObjectName("AcademyAttemptLabel")
        theme_manager.apply_style(
            label,
            f"color: {Colors.FG_SECONDARY}; font-size: {Fonts.SIZE_SMALL}px; background: transparent;",
        )
        col.addWidget(label)
        return box

    def _resume_course(self, course_id: str) -> None:
        attempt = self._resumable_attempt(course_id)
        if attempt is None or self._on_resume_course is None:
            self._start_course(course_id)
            return
        self.accept()
        self._on_resume_course(course_id, attempt)

    def _open_challenge(self, challenge_id: str) -> None:
        self.accept()
        if self._on_open_challenge is not None:
            self._on_open_challenge(challenge_id)

    def _start_course(self, course_id: str) -> None:
        self._on_start_course(course_id)
        self.accept()

    def _reset_course(self, course_id: str) -> None:
        if hasattr(self.tutorial_manager, "reset_course"):
            self.tutorial_manager.reset_course(course_id)
            self._populate_courses()
