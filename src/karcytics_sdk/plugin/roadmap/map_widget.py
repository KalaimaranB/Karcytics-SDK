"""The roadmap map widget: shows a layout through ``MapPainter`` and turns input into selection and zoom.

Click a station to select it (``node_selected`` gives its id, "" for none). The map can be zoomed
(``set_zoom``), but it doesn't scroll itself: it asks its view to, with ``zoom_requested``
(Ctrl+wheel, a pinch), ``focus_requested`` (a double-click on a station) and ``pan_requested``
(dragging the empty map).

Locked tracks are fogged; the fog lifts while the pointer is over one (or a station in it is
selected). ``celebrate`` plays a burst on things done since the learner last looked.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QPointF, QRectF, QSizeF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QHideEvent,
    QMouseEvent,
    QNativeGestureEvent,
    QPainter,
    QPaintEvent,
    QShowEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from ...academy.roadmaps import Roadmap, RoadmapStatus
from .layout import MapLayout, layout_map
from .motion import MapMotion, fog_targets
from .paint import TITLE_ZOOM, MapPainter
from .style import title_rect
from .video_marks import MarkSet

MIN_ZOOM = 0.3
MAX_ZOOM = 1.5
PULSE_MS = 50


def _scaled(layout: MapLayout, zoom: float) -> QSizeF:
    """A layout's size at ``zoom``."""
    return QSizeF(layout.width * zoom, layout.height * zoom)


class RoadmapMap(QWidget):
    """The painted map of one roadmap, with the learner's status."""

    node_selected = Signal(str)
    stage_selected = Signal(str)  # a click on a track's own space (not a station): show the stage
    zoom_requested = Signal(float, QPointF)  # the new zoom, and the widget point to keep still
    pan_requested = Signal(float, float)  # dx, dy in widget pixels
    focus_requested = Signal(str)  # a station was double-clicked: zoom in on it
    video_requested = Signal(str, str)  # a video's mark was clicked: node id, video id

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._roadmap: Roadmap | None = None
        self._status: RoadmapStatus | None = None
        self._layout = MapLayout()
        self._selected = ""
        self._hovered = ""
        self.videos = MarkSet()  # the marks of the stations' videos (set ``videos.watched``)
        self._zoom = 1.0
        self._drag_from: QPointF | None = None
        self._press_at: QPointF | None = None
        self._selected_stage = ""
        self._peek = ""  # the stage under the pointer
        self._max_rows: int | None = None  # the layout's row cap (None: the roadmap's own shape)
        self.motion = MapMotion()  # the pulse, the light to the next station, fog, celebrations
        self._pulse = QTimer(self)
        self._pulse.setInterval(PULSE_MS)
        self._pulse.timeout.connect(self._on_pulse)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setObjectName("academy_roadmap_map")

    # ── Data ──────────────────────────────────────────────────────────────

    def set_roadmap(self, roadmap: Roadmap, status: RoadmapStatus, max_rows: int | None = None) -> None:
        """Show ``roadmap`` with the learner's ``status``, each stage in at most ``max_rows`` rows."""
        self._roadmap, self._status, self._max_rows = roadmap, status, max_rows
        self._layout = layout_map(roadmap, max_rows)
        self.videos.place(roadmap, self._layout)
        self._selected = self._hovered = self._peek = self._selected_stage = ""
        self.motion.reset(self._fog_targets())
        self._apply_size()

    def relayout(self, max_rows: int | None) -> bool:
        """Lay the same roadmap out again with another row cap; keeps the selection. Changed?"""
        if self._roadmap is None or max_rows == self._max_rows:
            return False
        self._max_rows = max_rows
        self._layout = layout_map(self._roadmap, max_rows)
        self.videos.place(self._roadmap, self._layout)
        self._apply_size()
        return True

    def celebrate(self, keys: list[str]) -> None:
        """Play a burst on each of ``keys`` (node ids, ``badge:<stage>``, the trophy), in turn."""
        self.motion.celebrate(keys)
        self.update()

    def _fog_targets(self) -> dict[str, float]:
        """Fog over every locked track and capstone, except the one being looked at."""
        if self._roadmap is None or self._status is None:
            return {}
        selected = self._roadmap.stage_of(self._selected) if self._selected else None
        looking = {self._peek, self._selected_stage} | ({selected.id} if selected else set())
        return fog_targets(self._roadmap, self._status, looking)

    @property
    def layout_data(self) -> MapLayout:
        """The current layout."""
        return self._layout

    @property
    def selected(self) -> str:
        """The selected node's id, or ""."""
        return self._selected

    def select(self, node_id: str) -> None:
        """Select a node by id ("" clears), and say so."""
        if self._roadmap is None or (node_id and self._roadmap.node(node_id) is None):
            node_id = ""
        if node_id != self._selected or self._selected_stage:
            self._selected, self._selected_stage = node_id, ""
            self.update()
        self.node_selected.emit(node_id)

    @property
    def selected_stage(self) -> str:
        """The stage selected by clicking its track, or ""."""
        return self._selected_stage

    def select_stage(self, stage_id: str) -> None:
        """Select a stage (its track is outlined and the detail panel describes it), and say so."""
        if self._roadmap is None or self._roadmap.stage(stage_id) is None:
            return
        self._selected, self._selected_stage = "", stage_id
        self.update()
        self.stage_selected.emit(stage_id)

    def stage_at(self, pos: QPointF) -> str:
        """The stage whose track is under a widget position, or ""."""
        point = self.to_map(pos)
        return next((sid for sid, lane in self._layout.lanes.items() if lane.rect.contains(point)), "")

    # ── Zoom and coordinates ──────────────────────────────────────────────

    @property
    def zoom(self) -> float:
        """The current zoom (1 is full size)."""
        return self._zoom

    def set_zoom(self, zoom: float) -> float:
        """Set the zoom, within limits; returns the zoom used."""
        self._zoom = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        self._apply_size()
        return self._zoom

    def fit_zoom(self, width: float, height: float) -> float:
        """The zoom that shows the whole map in ``width`` × ``height``."""
        if self._layout.width <= 0 or self._layout.height <= 0:
            return 1.0
        return max(MIN_ZOOM, min(1.0, width / self._layout.width, height / self._layout.height))

    def _apply_size(self) -> None:
        size = _scaled(self._layout, self._zoom)
        self.setMinimumSize(math.ceil(size.width()), math.ceil(size.height()))
        self.updateGeometry()
        self.update()

    def offset(self) -> QPointF:
        """Where the map's origin is in the widget: centred when the widget is bigger."""
        size = _scaled(self._layout, self._zoom)
        return QPointF(
            max(0.0, (self.width() - size.width()) / 2),
            max(0.0, (self.height() - size.height()) / 2),
        )

    def to_map(self, pos: QPointF) -> QPointF:
        """A widget point in map coordinates."""
        p = pos - self.offset()
        return QPointF(p.x() / self._zoom, p.y() / self._zoom)

    def to_widget(self, point: QPointF) -> QPointF:
        """A map point in widget coordinates."""
        return QPointF(point.x() * self._zoom, point.y() * self._zoom) + self.offset()

    def node_at(self, pos: QPointF) -> str:
        """The node at a widget position (its station, or its title when titles show), or ""."""
        if self._roadmap is None:
            return ""
        p = self.to_map(pos)
        titles = self._zoom >= TITLE_ZOOM
        for node in self._roadmap.nodes():
            centre = self._layout.points.get(node.id)
            if centre is None:
                continue
            r = self._layout.radius(node.id, self._roadmap)
            if math.hypot(p.x() - centre.x(), p.y() - centre.y()) <= r + 5 / self._zoom:
                return node.id
            if titles and title_rect(centre, r).contains(p):
                return node.id
        return ""

    # ── Input ─────────────────────────────────────────────────────────────

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Pan while dragging; otherwise track the station under the pointer."""
        if self._drag_from is not None:
            delta = event.position() - self._drag_from
            self.pan_requested.emit(-delta.x(), -delta.y())
            return
        self._peek = self.stage_at(event.position())
        mark = self.videos.at(self.to_map(event.position()))
        if self.videos.hover(mark):
            self.setToolTip(f"Watch first (optional): {mark.video.title}" if mark else "")
            self.update()
        hovered = "" if mark else self.node_at(event.position())
        if hovered != self._hovered:
            self._hovered = hovered
            node = self._roadmap.node(hovered) if (hovered and self._roadmap) else None
            if not mark:
                self.setToolTip(node.title if node is not None and self._zoom < TITLE_ZOOM else "")
            self.update()
        pointing = mark is not None or bool(self._hovered)
        self.setCursor(Qt.CursorShape.PointingHandCursor if pointing else Qt.CursorShape.OpenHandCursor)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        """Forget the hover."""
        self._hovered = self._peek = self.videos.hovered = ""
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Select the station clicked; elsewhere start a drag (a click without one picks a track)."""
        if event.button() == Qt.MouseButton.LeftButton:
            mark = self.videos.at(self.to_map(event.position()))
            if mark is not None:
                self.select(mark.node_id)
                self.video_requested.emit(mark.node_id, mark.video.id)
                super().mousePressEvent(event)
                return
            hit = self.node_at(event.position())
            if hit:
                self.select(hit)
            else:
                self._drag_from = self._press_at = event.position()
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """End a drag; a click that didn't drag picks the track under it, or clears."""
        if self._drag_from is not None:
            self._drag_from = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        if self._press_at is not None:
            moved = event.position() - self._press_at
            self._press_at = None
            if abs(moved.x()) + abs(moved.y()) < 5:
                stage = self.stage_at(event.position())
                if stage:
                    self.select_stage(stage)
                else:
                    self.select("")
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """Zoom in on a double-clicked station."""
        hit = self.node_at(event.position())
        if hit:
            self.focus_requested.emit(hit)
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        """Ctrl (Cmd on a Mac) + wheel zooms around the pointer; a plain wheel scrolls."""
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            steps = event.angleDelta().y() / 120
            self.zoom_requested.emit(self._zoom * (1.12**steps), event.position())
            event.accept()
            return
        event.ignore()

    def event(self, event: QEvent) -> bool:
        """A trackpad pinch zooms around the fingers."""
        if (
            event.type() == QEvent.Type.NativeGesture
            and isinstance(event, QNativeGestureEvent)
            and event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture
        ):
            self.zoom_requested.emit(self._zoom * (1 + event.value()), event.position())
            return True
        return super().event(event)

    # ── Painting ──────────────────────────────────────────────────────────

    def showEvent(self, event: QShowEvent) -> None:
        """Pulse the stations that can be started while the map is on screen."""
        self._pulse.start()
        super().showEvent(event)

    def hideEvent(self, event: QHideEvent) -> None:
        """Stop pulsing off screen."""
        self._pulse.stop()
        super().hideEvent(event)

    def _on_pulse(self) -> None:
        self.motion.step(PULSE_MS / 1000, self._fog_targets())
        if self._status is not None:
            self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw the board and the map."""
        if self._roadmap is None or self._status is None:
            return
        painter = QPainter(self)
        MapPainter(
            self._roadmap,
            self._status,
            self._layout,
            zoom=self._zoom,
            phase=self.motion.phase,
            selected=self._selected,
            hovered=self._hovered,
            selected_stage=self._selected_stage,
            fog=self.motion.fog_now(),
            celebrate=self.motion.bursts_now(),
            travel=self.motion.travel,
            watched=self.videos.watched,
            hovered_video=self.videos.hovered,
        ).paint(painter, QRectF(self.rect()).adjusted(1, 1, -1, -1), self.offset())
        painter.end()
