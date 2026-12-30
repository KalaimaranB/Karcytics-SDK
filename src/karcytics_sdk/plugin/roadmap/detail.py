"""The side panel of the Academy's Roadmaps page, and the map's legend.

Until a station is picked the panel shows the roadmap's stages; then it shows that course or
challenge: what it is, what it needs, what it earns, and how to start it. Courses run inside their
module, so the panel's button asks to open the module (``module_requested``) and the learner starts
the course from the module's Academy. Every text here comes from a module, so it is shown as plain
text, never rich text.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...academy.installed import InstalledRoadmap
from ...academy.roadmaps import Node, Roadmap, RoadmapStatus, Stage
from ..plugin_theme import Colors, Fonts, theme_manager
from .details import add_details
from .glyphs import (
    CHALLENGE,
    CHECK,
    COURSE,
    CUP,
    LOCK,
    MEDAL,
    OPEN,
    PLANNED,
    READY,
    pixmap,
)
from .medal import BadgeShelf, shelf_medals
from .stage_detail import build_stage
from .style import stage_colour
from .widgets import (
    KIND_TEXT,
    STAGE_TEXT,
    STATE_TEXT,
    hours,
    icon_label,
    indent,
    plain_label,
)

DETAIL_WIDTH = 330


class Legend(QWidget):
    """What the station shapes and states mean."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        self._items = [
            (COURSE, "Course"),
            (CHALLENGE, "Challenge"),
            (CHECK, "Done"),
            (READY, "Ready"),
            (PLANNED, "Coming soon"),
            (LOCK, "Locked"),
        ]
        self._icons: list[QLabel] = []
        self._labels: list[QLabel] = []
        for glyph, text in self._items:
            icon = icon_label(glyph, 12, Colors.FG_SECONDARY)
            label = plain_label(text, wrap=False)
            label.setFont(Fonts.CAPTION)
            row.addWidget(icon)
            row.addSpacing(-10)  # the icon sits by its word; the row's spacing parts the items
            row.addWidget(label)
            self._icons.append(icon)
            self._labels.append(label)
        row.addStretch()
        self.apply_styles()

    def apply_styles(self) -> None:
        """Follow the theme."""
        for (glyph, _), icon in zip(self._items, self._icons, strict=True):
            icon.setPixmap(pixmap(glyph, 12, Colors.FG_SECONDARY))
        for label in self._labels:
            theme_manager.apply_style(label, f"color: {Colors.FG_SECONDARY}; background: transparent;")


class RoadmapDetail(QFrame):
    """The side panel: the roadmap's stages, or the selected node."""

    station_requested = Signal(str, str, str)  # module id, "course" or "challenge", node id
    node_requested = Signal(str)  # a station was picked from a stage's list
    video_requested = Signal(str, str)  # node id, video id: play it

    def __init__(self, parent: QWidget | None = None, host_module: str = "") -> None:
        """``host_module``: the module the panel is shown inside, if any (see ``RoadmapsView``)."""
        super().__init__(parent)
        self.setObjectName("academy_roadmap_detail")
        self.setFixedWidth(DETAIL_WIDTH)
        self._host_module = host_module
        self._entry: InstalledRoadmap | None = None
        self._node_id = ""
        self._stage_id = ""
        self._watched: frozenset[str] = frozenset()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(1, 1, 1, 1)  # inside the rounded border
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("academy_roadmap_detail_body")
        self._scroll.setWidget(body)
        self._scroll.viewport().setAutoFillBackground(False)
        outer.addWidget(self._scroll)
        # A long stage (ten stations, a rule, what opens it) scrolls; nothing is squeezed.
        self._layout = QVBoxLayout(body)
        self._layout.setContentsMargins(19, 19, 19, 19)
        self._layout.setSpacing(10)
        self.apply_styles()

    # Public ------------------------------------------------------------------

    def set_watched(self, video_ids: frozenset[str]) -> None:
        """The videos watched, so their lines say so; redraws a shown station."""
        self._watched = frozenset(video_ids)
        if self._entry is not None and self._node_id:
            self.show_node(self._node_id)

    def show_roadmap(self, entry: InstalledRoadmap) -> None:
        """Show the roadmap's overview."""
        self._entry, self._node_id, self._stage_id = entry, "", ""
        self._rebuild()

    def show_node(self, node_id: str) -> None:
        """Show one node ("" goes back to the overview)."""
        self._node_id, self._stage_id = node_id, ""
        self._rebuild()

    def show_stage(self, stage_id: str) -> None:
        """Show one stage: what it is about, what opens and completes it, and its stations."""
        self._node_id, self._stage_id = "", stage_id
        self._rebuild()

    @property
    def stage_id(self) -> str:
        """The stage shown, or ""."""
        return self._stage_id

    @property
    def node_id(self) -> str:
        """The node shown, or "" for the overview."""
        return self._node_id

    def apply_styles(self) -> None:
        """Follow the theme."""
        theme_manager.apply_style(
            self,
            f"""
            QFrame#academy_roadmap_detail {{
                background-color: {Colors.BG_DARK};
                border: 1px solid {Colors.BORDER};
                border-radius: 14px;
            }}
            QScrollArea, QWidget#academy_roadmap_detail_body {{
                background: transparent; border: none;
            }}
            QScrollBar:vertical {{ width: 8px; background: transparent; margin: 6px 2px; }}
            QScrollBar::handle:vertical {{
                background: {Colors.BORDER}; border-radius: 3px; min-height: 24px;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
            """,
        )
        if self._entry is not None:
            self._rebuild()

    # Building ----------------------------------------------------------------

    def _clear(self) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()  # off screen now, not when the deferred delete runs
                widget.setParent(None)
                widget.deleteLater()

    def _rebuild(self) -> None:
        self._clear()
        if self._entry is None:
            return
        roadmap = self._entry.roadmap
        node = roadmap.node(self._node_id) if self._node_id else None
        stage = roadmap.stage(self._stage_id) if self._stage_id else None
        if node is not None:
            self._build_node(self._entry, node)
        elif stage is not None:
            build_stage(self, self._entry, stage)
        else:
            self._build_overview(self._entry)
        self._layout.addStretch()
        self._scroll.verticalScrollBar().setValue(0)

    def add_text(self, text: str, *, colour: str, font: QFont | None = None, wrap: bool = True) -> QLabel:
        label = plain_label(text, wrap=wrap)
        label.setFont(font or Fonts.BODY)
        theme_manager.apply_style(label, f"color: {colour}; background: transparent; border: none;")
        self._layout.addWidget(label)
        return label

    def add_icon_text(
        self, svg: str, text: str, *, colour: str, font: QFont | None = None, icon_colour: str = "", size: int = 14
    ) -> QLabel:
        """A line led by an icon; the text wraps beside it."""
        row = QWidget()
        theme_manager.apply_style(row, "background: transparent; border: none;")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        label = plain_label(text)
        label.setFont(font or Fonts.BODY)
        theme_manager.apply_style(label, f"color: {colour}; background: transparent; border: none;")
        layout.addWidget(icon_label(svg, size, icon_colour or colour), 0, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(label, 1)
        self._layout.addWidget(row)
        return label

    def chip(self, text: str, colour: str, filled: bool = False) -> QLabel:
        label = plain_label(f" {text} ", wrap=False)
        label.setFont(Fonts.CAPTION)
        background = colour if filled else "transparent"
        foreground = Colors.BG_DARKEST if filled else colour
        theme_manager.apply_style(
            label,
            f"color: {foreground}; background: {background}; border: 1px solid {colour};"
            "border-radius: 8px; padding: 2px 6px; font-weight: bold;",
        )
        return label

    def add_widget(self, widget: QWidget) -> None:
        """Add a widget at the end of the panel."""
        self._layout.addWidget(widget)

    def add_row(self, *widgets: QWidget) -> None:
        row = QWidget()
        theme_manager.apply_style(row, "background: transparent; border: none;")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        for widget in widgets:
            layout.addWidget(widget)
        layout.addStretch()
        self._layout.addWidget(row)

    def add_divider(self) -> None:
        line = QFrame()
        line.setFixedHeight(1)
        theme_manager.apply_style(line, f"background: {Colors.BORDER}; border: none;")
        self._layout.addWidget(line)

    def _build_overview(self, entry: InstalledRoadmap) -> None:
        roadmap, status = entry.roadmap, entry.status
        self.add_text("ROADMAP", colour=Colors.FG_SECONDARY, font=Fonts.CAPTION)
        self.add_icon_text(
            roadmap.icon or CUP,
            roadmap.title,
            colour=Colors.FG_PRIMARY,
            font=Fonts.H2,
            icon_colour=Colors.ACCENT_WARNING,
            size=26,
        )
        if roadmap.description:
            self.add_text(roadmap.description, colour=Colors.FG_SECONDARY)
        add_details(self, roadmap.details, Colors.ACCENT_PRIMARY)
        nodes = roadmap.nodes()
        ready = sum(1 for n in nodes if n.status == "ready")
        self.add_text(
            f"{len(nodes)} steps · {ready} ready, {len(nodes) - ready} coming soon · {hours(roadmap.minutes)}",
            colour=Colors.FG_SECONDARY,
            font=Fonts.CAPTION,
        )
        medals = shelf_medals(entry)
        if medals:
            self.add_divider()
            earned = sum(1 for m in medals if m.earned)
            self.add_text(
                f"BADGES  ·  {earned} of {len(medals)} earned",
                colour=Colors.FG_SECONDARY,
                font=Fonts.CAPTION,
            )
            self.add_widget(BadgeShelf(medals))
        self.add_divider()
        for stage in roadmap.stages:
            self._stage_line(roadmap, status, stage)
        self.add_divider()
        self.add_text(
            "Pick any station on the map to see what it teaches.",
            colour=Colors.FG_SECONDARY,
            font=Fonts.CAPTION,
        )

    def _stage_line(self, roadmap: Roadmap, status: RoadmapStatus, stage: Stage) -> None:
        colour = stage_colour(roadmap, stage.id).name()
        done = sum(1 for n in stage.nodes if status.nodes.get(n.id) == "done")
        state = status.stages.get(stage.id, "locked")
        title = plain_label(stage.title, wrap=False)
        title.setFont(Fonts.H3)
        theme_manager.apply_style(title, f"color: {colour}; background: transparent; border: none;")
        icon = icon_label(stage.icon or OPEN, 16, colour)
        note = plain_label(f"{done}/{len(stage.nodes)} · {STAGE_TEXT[state]}", wrap=False)
        note.setFont(Fonts.CAPTION)
        theme_manager.apply_style(note, f"color: {Colors.FG_SECONDARY}; background: transparent; border: none;")
        self.add_row(icon, title, note)
        if stage.badge:
            badge = plain_label(stage.badge, wrap=False)
            badge.setFont(Fonts.CAPTION)
            theme_manager.apply_style(badge, f"color: {Colors.FG_SECONDARY}; background: transparent; border: none;")
            self.add_row(indent(22), icon_label(MEDAL, 13, colour), badge)

    def _build_node(self, entry: InstalledRoadmap, node: Node) -> None:
        roadmap, status = entry.roadmap, entry.status
        stage = roadmap.stage_of(node.id)
        colour = stage_colour(roadmap, stage.id).name() if stage else Colors.ACCENT_PRIMARY
        state = status.nodes.get(node.id, "locked")
        kind = "CAPSTONE" if stage is not None and stage.kind == "capstone" else KIND_TEXT[node.kind]
        self.add_row(self.chip(kind, colour, filled=True), self.chip(stage.title if stage else "", colour))
        heading = f"{node.code}  ·  {node.title}" if node.code and node.code != node.title else node.title
        self.add_text(heading, colour=Colors.FG_PRIMARY, font=Fonts.H2)

        state_text = STATE_TEXT[state]
        if state == "in_progress":
            state_text += f" · {round(100 * status.fractions.get(node.id, 0.0))}%"
        state_colour = {
            "done": Colors.ACCENT_SUCCESS,
            "available": colour,
            "in_progress": colour,
            "planned": Colors.FG_SECONDARY,
        }.get(state, Colors.FG_SECONDARY)
        meta = [f"{node.minutes} min"] if node.minutes else []
        meta.append(entry.name_of(roadmap.module_of(node)))
        self.add_row(self.chip(state_text, state_colour))
        self.add_text("  ·  ".join(meta), colour=Colors.FG_SECONDARY, font=Fonts.CAPTION)

        if node.description:
            self.add_text(node.description, colour=Colors.FG_PRIMARY)
        if node.badge:
            self.add_icon_text(MEDAL, f"Earns {node.badge}", colour=Colors.ACCENT_WARNING, font=Fonts.CAPTION)
        self._videos(node)
        add_details(self, node.details, colour)

        needs = self._needs(roadmap, status, node, stage)
        if needs:
            self.add_divider()
            self.add_text("NEEDS", colour=Colors.FG_SECONDARY, font=Fonts.CAPTION)
            for done, text in needs:
                mark, tone = (CHECK, Colors.ACCENT_SUCCESS) if done else (OPEN, Colors.FG_SECONDARY)
                self.add_icon_text(mark, text, colour=tone, font=Fonts.CAPTION, size=12)
        self.add_divider()
        self._action(entry, node, state)

    def _videos(self, node: Node) -> None:
        """The station's videos, to watch first: optional, so they never block anything."""
        if not node.videos:
            return
        self.add_divider()
        self.add_text("WATCH FIRST (OPTIONAL)", colour=Colors.FG_SECONDARY, font=Fonts.CAPTION)
        for video in node.videos:
            watched = video.id in self._watched
            length = f" · {video.minutes} min" if video.minutes else ""
            button = QPushButton(f"{'✓' if watched else '▶'}  {video.title}{length}")
            button.setObjectName("academy_roadmap_video")
            button.setToolTip("Watched. Watch again" if watched else "Play the video")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFont(Fonts.CAPTION)
            tone = Colors.FG_SECONDARY if watched else Colors.ACCENT_PRIMARY
            theme_manager.apply_style(
                button,
                f"""
                QPushButton {{
                    color: {tone}; background: transparent; text-align: left;
                    border: 1px solid {tone}; border-radius: 8px; padding: 6px 10px;
                }}
                QPushButton:hover {{ background-color: {Colors.BG_DARK}; }}
                """,
            )
            button.clicked.connect(lambda *_, v=video.id: self.video_requested.emit(node.id, v))
            self._layout.addWidget(button)

    def _needs(
        self, roadmap: Roadmap, status: RoadmapStatus, node: Node, stage: Stage | None
    ) -> list[tuple[bool, str]]:
        out: list[tuple[bool, str]] = []
        if stage is not None:
            for stage_id in stage.requires:
                required = roadmap.stage(stage_id)
                if required is not None:
                    out.append((status.stages.get(stage_id) == "complete", f"{required.title} complete"))
        for r in node.requires:
            other = roadmap.node(r)
            if other is not None:
                label = f"{other.code}  {other.title}" if other.code else other.title
                out.append((status.nodes.get(r) == "done", label))
        return out

    def _action(self, entry: InstalledRoadmap, node: Node, state: str) -> None:
        module_id = entry.roadmap.module_of(node)
        name = entry.name_of(module_id)
        if state == "planned":
            self.add_text(
                "This one is still being written. It's on the map so you can see where the roadmap goes.",
                colour=Colors.FG_SECONDARY,
                font=Fonts.CAPTION,
            )
            return
        if state == "locked":
            self.add_text("Finish what it needs first.", colour=Colors.FG_SECONDARY, font=Fonts.CAPTION)
            return
        if not entry.installed(module_id):
            self.add_text(
                f"Install {name} from the Plugin Store to take it.",
                colour=Colors.FG_SECONDARY,
                font=Fonts.CAPTION,
            )
            return
        if module_id != self._host_module:  # inside its own module it simply starts
            self.add_text(
                f"It runs in {name}, which opens straight into it.",
                colour=Colors.FG_SECONDARY,
                font=Fonts.CAPTION,
            )
        button = QPushButton(_action_label(node.kind, state))
        button.setObjectName("academy_roadmap_open_module")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFont(Fonts.BODY)
        theme_manager.apply_style(
            button,
            f"""
            QPushButton {{
                background-color: {Colors.ACCENT_PRIMARY};
                color: {Colors.BG_DARKEST};
                border: none;
                border-radius: 8px;
                padding: 9px 18px;
                font-weight: bold;
            }}
            QPushButton:hover {{ background-color: {Colors.ACCENT_PRIMARY_HOVER}; }}
            """,
        )
        button.clicked.connect(lambda *_: self.station_requested.emit(module_id, node.kind, node.id))
        self._layout.addWidget(button)


def _action_label(kind: str, state: str) -> str:
    """The station button's words: what pressing it will do."""
    noun = "challenge" if kind == "challenge" else "course"
    if state == "done":
        return f"Revisit {noun}"
    if state == "in_progress":
        return f"Continue {noun}"
    return f"Start {noun}"
