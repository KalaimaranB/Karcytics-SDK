"""The Academy's Roadmaps page: a roadmap's map, its progress, and the selected station's details.

The map (``RoadmapMap``) opens fitted to the whole roadmap and follows the window's size until the
learner zooms (the buttons, Ctrl+scroll, a pinch, or a double-click on a station). Beside it,
``RoadmapDetail`` shows the roadmap or the selected station.

A station's videos (its "▶ N min" marks, and its panel's "Watch first") play in a ``VideoPlayer``
window; ``watched`` remembers which were watched to the end.
"""

from __future__ import annotations

import shiboken6
from PySide6.QtCore import QPointF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...academy.installed import TROPHY_MILESTONE, InstalledRoadmap, MilestoneStore, WatchedVideos
from ..plugin_theme import Colors, Fonts, theme_manager
from .ceremony import BadgeCeremony, awards_for
from .detail import Legend, RoadmapDetail
from .glyphs import CUP, pixmap
from .layout import TROPHY, best_rows
from .map_widget import RoadmapMap
from .player import VideoPlayer, can_play
from .widgets import plain_label


class RoadmapsView(QWidget):
    """Every installed roadmap: a picker (when there are several), the header, the map and details."""

    station_requested = Signal(str, str, str)  # module id, "course" or "challenge", node id

    def __init__(
        self,
        roadmaps: list[InstalledRoadmap],
        parent: QWidget | None = None,
        seen: MilestoneStore | None = None,
        host_module: str = "",
        watched: WatchedVideos | None = None,
    ) -> None:
        """``host_module``: the module this page is shown inside ("" in the Hub), whose stations
        start in place, so the side panel doesn't say they open another window.
        """
        super().__init__(parent)
        self._roadmaps = roadmaps
        self._host_module = host_module
        self._seen = seen  # None: nothing is celebrated (and nothing is written)
        self._watched = watched  # None: no video counts as watched (and nothing is written)
        self.player: QWidget | None = None  # the video playing, if any
        self._bursts: list[str] = []  # the map's bursts, played once the awards close
        self._current: InstalledRoadmap | None = None
        self._fit_mode = True  # follow the window's size until the learner zooms
        theme_manager.apply_style(self, "background: transparent;")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        self._build_picker(outer)
        self._build_header(outer)
        self._build_tools(outer)
        self._build_body(outer)
        self.map.node_selected.connect(self.detail.show_node)
        self.map.stage_selected.connect(self.detail.show_stage)
        self.detail.node_requested.connect(self.map.select)
        self.map.zoom_requested.connect(self._zoom_at)
        self.map.pan_requested.connect(self._pan)
        self.map.focus_requested.connect(self.focus_node)
        self.detail.station_requested.connect(self.station_requested)
        self.map.video_requested.connect(self.play_video)
        self.detail.video_requested.connect(self.play_video)
        self.ceremony = BadgeCeremony(self)
        self.ceremony.finished.connect(self._play_bursts)
        theme_manager.theme_changed.connect(self.apply_styles)
        self.apply_styles()
        if roadmaps:
            self.show_roadmap(0)

    def _build_picker(self, outer: QVBoxLayout) -> None:
        """One button per roadmap, shown when there is more than one."""
        self._picker = QWidget()
        picker_row = QHBoxLayout(self._picker)
        picker_row.setContentsMargins(0, 0, 0, 0)
        picker_row.setSpacing(8)
        self._picker_group = QButtonGroup(self)
        self._picker_buttons: list[QPushButton] = []
        for i, entry in enumerate(self._roadmaps):
            button = QPushButton(entry.roadmap.title)
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFont(Fonts.CAPTION)
            self._picker_group.addButton(button, i)
            picker_row.addWidget(button)
            self._picker_buttons.append(button)
        picker_row.addStretch()
        self._picker_group.idClicked.connect(self._on_pick)
        self._picker.setVisible(len(self._roadmaps) > 1)
        outer.addWidget(self._picker)

    def _build_header(self, outer: QVBoxLayout) -> None:
        """The roadmap's title and description, and the learner's progress."""
        header = QHBoxLayout()
        header.setSpacing(20)
        titles = QVBoxLayout()
        titles.setSpacing(4)
        self.title = plain_label(wrap=False)
        self.title.setFont(Fonts.H2)
        self.title_icon = QLabel()
        self.title_icon.setFixedSize(26, 26)
        self.subtitle = plain_label()
        self.subtitle.setFont(Fonts.BODY)
        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        title_row.addWidget(self.title_icon)
        title_row.addWidget(self.title, 1)
        titles.addLayout(title_row)
        titles.addWidget(self.subtitle)
        header.addLayout(titles, 1)
        progress_box = QVBoxLayout()
        progress_box.setSpacing(4)
        self.progress_label = plain_label(wrap=False)
        self.progress_label.setFont(Fonts.CAPTION)
        self.progress_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedSize(240, 8)
        progress_box.addWidget(self.progress_label)
        progress_box.addWidget(self.progress, 0, Qt.AlignmentFlag.AlignRight)
        header.addLayout(progress_box)
        outer.addLayout(header)

    def _build_tools(self, outer: QVBoxLayout) -> None:
        """The legend and the zoom buttons."""
        tools = QHBoxLayout()
        tools.setSpacing(6)
        self.legend = Legend()
        tools.addWidget(self.legend, 1)
        self.zoom_label = plain_label(wrap=False)
        self.zoom_label.setFont(Fonts.CAPTION)
        self.zoom_label.setMinimumWidth(40)
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.zoom_buttons: list[QPushButton] = []
        for text, tip, slot in (
            ("−", "Zoom out (Ctrl+scroll or pinch)", self.zoom_out),
            ("Fit", "Show the whole roadmap", self.zoom_fit),
            ("+", "Zoom in (Ctrl+scroll or pinch)", self.zoom_in),
        ):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFont(Fonts.CAPTION)
            button.clicked.connect(lambda *_, s=slot: s())
            tools.addWidget(button)
            self.zoom_buttons.append(button)
        tools.addWidget(self.zoom_label)
        outer.addLayout(tools)

    def _build_body(self, outer: QVBoxLayout) -> None:
        """The map, scrollable, and the detail panel beside it."""
        body = QHBoxLayout()
        body.setSpacing(14)
        self.map = RoadmapMap()
        self.map_scroll = QScrollArea()
        self.map_scroll.setWidgetResizable(True)
        self.map_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.map_scroll.setWidget(self.map)
        self.map_scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        theme_manager.apply_style(
            self.map_scroll,
            "QScrollArea { background: transparent; } QScrollArea > QWidget > QWidget { background: transparent; }",
        )
        body.addWidget(self.map_scroll, 1)
        self.detail = RoadmapDetail(host_module=self._host_module)
        body.addWidget(self.detail)
        outer.addLayout(body, 1)

    @property
    def current(self) -> InstalledRoadmap | None:
        """The roadmap shown."""
        return self._current

    def show_roadmap(self, index: int) -> None:
        """Show the roadmap at ``index`` in the picker."""
        if not 0 <= index < len(self._roadmaps):
            return
        entry = self._roadmaps[index]
        self._current = entry
        self._picker_buttons[index].setChecked(True)
        roadmap, status = entry.roadmap, entry.status
        self.title.setText(roadmap.title)
        self._paint_title_icon()
        self.subtitle.setText(roadmap.description)
        total = len(roadmap.nodes())
        done = status.done_count
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)
        self.progress_label.setText(f"{done} of {total} done  ·  {entry.module_name}")
        self.map.set_roadmap(roadmap, status)
        self.detail.show_roadmap(entry)
        self._show_watched()
        self._celebrate(entry)
        self._fit_mode = True
        QTimer.singleShot(0, self._fit_later)

    # ── Videos ────────────────────────────────────────────────────────────

    def watched_ids(self) -> frozenset[str]:
        """The current roadmap's videos the learner has watched."""
        if self._current is None or self._watched is None:
            return frozenset()
        ids = (v.id for n in self._current.roadmap.nodes() for v in n.videos)
        return frozenset(i for i in ids if self._watched.watched(i))

    def _show_watched(self) -> None:
        ids = self.watched_ids()
        self.map.videos.watched = ids
        self.map.update()
        self.detail.set_watched(ids)

    def play_video(self, node_id: str, video_id: str) -> None:
        """Play one of a station's videos in its own window."""
        entry = self._current
        node = entry.roadmap.node(node_id) if entry is not None else None
        video = next((v for v in node.videos if v.id == video_id), None) if node is not None else None
        if entry is None or video is None:
            return
        if not can_play():
            self.say(f"Open the Academy from the Karcytics Hub to watch “{video.title}”.")
            return
        files = entry.video_files(video)
        if files is None or files.missing():
            self.say(f"“{video.title}” isn't installed with {entry.module_name}. Update the module to get it.")
            return
        if self.player is not None and shiboken6.isValid(self.player):
            self.player.close()
        self.player = VideoPlayer(video, files, self, on_watched=self._on_watched)
        self.player.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.player.open()  # modal over its window: the Academy is a modal dialog itself
        self.player.raise_()
        self.player.activateWindow()

    def _on_watched(self, video_id: str) -> None:
        if self._watched is not None:
            self._watched.mark_watched(video_id)
        self._show_watched()

    def say(self, text: str) -> None:
        """Tell the learner something about a video."""
        QMessageBox.information(self, "Karcytics Academy", text)

    def _celebrate(self, entry: InstalledRoadmap) -> None:
        """Celebrate what was reached since the learner last looked, then remember it."""
        if self._seen is None:
            return
        news = self._seen.news(entry)
        self._seen.mark_seen(entry)
        self._bursts = [TROPHY if key == TROPHY_MILESTONE else key for key in news]
        awards = awards_for(entry, news)
        if awards:
            self.ceremony.play(awards)
        else:
            self._play_bursts()

    def _play_bursts(self) -> None:
        if self._bursts:
            self.map.celebrate(self._bursts)
            self._bursts = []

    # Zoom --------------------------------------------------------------------

    def _viewport(self) -> QSize:
        return self.map_scroll.viewport().size()

    def _fit_later(self) -> None:
        # Queued from show/resize: the page may have closed by the time it runs.
        if shiboken6.isValid(self) and shiboken6.isValid(self.map_scroll) and self._fit_mode:
            self.zoom_fit()

    def zoom_fit(self) -> None:
        """Show the whole roadmap, laid out to use the window's shape (wide: fewer, longer rows)."""
        size = self._viewport()
        if self._current is not None:
            rows = best_rows(self._current.roadmap, size.width() - 4, size.height() - 4)
            self.map.relayout(rows)
        self._set_zoom(self.map.fit_zoom(size.width() - 4, size.height() - 4), None)
        self._fit_mode = True

    def zoom_in(self) -> None:
        """Zoom in around the middle of the view."""
        self._zoom_at(self.map.zoom * 1.25, None)

    def zoom_out(self) -> None:
        """Zoom out around the middle of the view."""
        self._zoom_at(self.map.zoom / 1.25, None)

    def focus_node(self, node_id: str) -> None:
        """Zoom to full size and centre the view on a station."""
        centre = self.map.layout_data.points.get(node_id)
        if centre is None:
            return
        self._fit_mode = False
        self._set_zoom(max(1.0, self.map.zoom), None)
        target = self.map.to_widget(centre)
        view = self._viewport()
        self.map_scroll.horizontalScrollBar().setValue(int(target.x() - view.width() / 2))
        self.map_scroll.verticalScrollBar().setValue(int(target.y() - view.height() / 2))
        self.map.select(node_id)

    def _zoom_at(self, zoom: float, anchor: QPointF | None) -> None:
        """Zoom, keeping the map point under ``anchor`` (a map-widget point) where it is."""
        self._fit_mode = False
        self._set_zoom(zoom, anchor)

    def _set_zoom(self, zoom: float, anchor: QPointF | None) -> None:
        h, v = self.map_scroll.horizontalScrollBar(), self.map_scroll.verticalScrollBar()
        view = self._viewport()
        if anchor is None:  # the middle of what is on screen
            anchor = QPointF(h.value() + view.width() / 2, v.value() + view.height() / 2)
        on_screen = QPointF(anchor.x() - h.value(), anchor.y() - v.value())
        point = self.map.to_map(anchor)
        self.map.set_zoom(zoom)
        size = self.map.minimumSize()
        self.map.resize(max(size.width(), view.width()), max(size.height(), view.height()))
        moved = self.map.to_widget(point)
        h.setValue(int(moved.x() - on_screen.x()))
        v.setValue(int(moved.y() - on_screen.y()))
        self.zoom_label.setText(f"{round(self.map.zoom * 100)}%")

    def _pan(self, dx: float, dy: float) -> None:
        h, v = self.map_scroll.horizontalScrollBar(), self.map_scroll.verticalScrollBar()
        h.setValue(int(h.value() + dx))
        v.setValue(int(v.value() + dy))

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Keep the whole roadmap in view until the learner zooms."""
        super().resizeEvent(event)
        if self._fit_mode and self._current is not None:
            QTimer.singleShot(0, self._fit_later)

    def _on_pick(self, index: int) -> None:
        self.show_roadmap(index)

    def _paint_title_icon(self) -> None:
        roadmap = self._current.roadmap if self._current is not None else None
        svg = (roadmap.icon if roadmap is not None else "") or CUP
        self.title_icon.setPixmap(pixmap(svg, 26, Colors.ACCENT_WARNING))

    def apply_styles(self) -> None:
        """Follow the theme."""
        self._paint_title_icon()
        theme_manager.apply_style(self.title, f"color: {Colors.FG_PRIMARY}; background: transparent;")
        theme_manager.apply_style(self.subtitle, f"color: {Colors.FG_SECONDARY}; background: transparent;")
        theme_manager.apply_style(self.progress_label, f"color: {Colors.FG_SECONDARY}; background: transparent;")
        theme_manager.apply_style(
            self.progress,
            f"""
            QProgressBar {{ background: {Colors.BG_MEDIUM}; border: none; border-radius: 4px; }}
            QProgressBar::chunk {{ background: {Colors.ACCENT_PRIMARY}; border-radius: 4px; }}
            """,
        )
        for button in self._picker_buttons:
            theme_manager.apply_style(
                button,
                f"""
                QPushButton {{
                    background: {Colors.BG_MEDIUM}; color: {Colors.FG_SECONDARY};
                    border: 1px solid {Colors.BORDER}; border-radius: 14px; padding: 6px 14px;
                }}
                QPushButton:checked {{
                    background: {Colors.ACCENT_PRIMARY}; color: {Colors.BG_DARKEST};
                    border: 1px solid {Colors.ACCENT_PRIMARY}; font-weight: bold;
                }}
                """,
            )
        self.legend.apply_styles()
        self.detail.apply_styles()
        theme_manager.apply_style(self.zoom_label, f"color: {Colors.FG_SECONDARY}; background: transparent;")
        for button in self.zoom_buttons:
            theme_manager.apply_style(
                button,
                f"""
                QPushButton {{
                    background: {Colors.BG_MEDIUM}; color: {Colors.FG_PRIMARY};
                    border: 1px solid {Colors.BORDER}; border-radius: 6px; padding: 3px 10px; min-width: 18px;
                }}
                QPushButton:hover {{ border: 1px solid {Colors.BORDER_FOCUS}; }}
                """,
            )
        self.map.update()
