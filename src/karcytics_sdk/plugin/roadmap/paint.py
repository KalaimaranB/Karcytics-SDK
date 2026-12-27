"""Painting a roadmap map: lanes, lines, stations, badges and the trophy, in the current theme.

``MapPainter`` draws one frame from a layout, the learner's status and the view's state (zoom,
pulse phase, selection, hover). Text that must stay readable is sized for the screen, so it grows
in map units as the map shrinks. Below ``TITLE_ZOOM`` a station shows its short name instead of
its title.

To stay calm, the map leads with what the learner can do: stations show the module's icon, only
the next station pulses (and carries a flag), "coming soon" stations and the lines into them
recede, and lines between tracks appear only for the station that is hovered or selected.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QTransform,
)

from ...academy.roadmaps import Node, Roadmap, RoadmapStatus, Stage
from ..plugin_theme import Colors, Fonts
from .colours import mix, with_alpha
from .effects import draw_celebration, draw_comet, draw_fog
from .glyphs import CHECK, CUP, LOCK, MEDAL
from .icons import draw_art, draw_icon
from .layout import (
    BADGE_R,
    COL_W,
    FORK,
    START,
    TROPHY,
    TROPHY_R,
    Edge,
    Lane,
    MapLayout,
    ancestors,
)
from .style import (
    TITLE_LINES,
    TITLE_W,
    make_font,
    stage_colour,
    title_rect,
    wrap,
)
from .video_marks import draw_video_marks

TITLE_ZOOM = 0.68  # below this, short names replace titles (the tooltip gives the title)
PLANNED_OPACITY = 0.5


def next_up(roadmap: Roadmap, status: RoadmapStatus) -> str:
    """The station to suggest: the first one in progress, else the first that can be started."""
    order = [n.id for n in roadmap.nodes()]
    for wanted in ("in_progress", "available"):
        found = next((i for i in order if status.nodes.get(i) == wanted), "")
        if found:
            return found
    return ""


@dataclass
class MapPainter:
    """Draws one frame of the map."""

    roadmap: Roadmap
    status: RoadmapStatus
    layout: MapLayout
    zoom: float = 1.0
    phase: float = 0.0  # the pulse of stations that can be started
    selected: str = ""
    hovered: str = ""
    selected_stage: str = ""
    next_up: str = ""  # set while painting
    fog: Mapping[str, float] = field(default_factory=dict)  # stage id -> 1 fogged … 0 clear
    celebrate: Mapping[str, float] = field(default_factory=dict)  # key -> progress 0 … 1
    travel: float = 0.0  # where the light on the line to the next station is, 0 … 1
    watched: frozenset[str] = frozenset()  # ids of the videos the learner has watched
    hovered_video: str = ""

    # ── Frame ─────────────────────────────────────────────────────────────

    def paint(self, painter: QPainter, board: QRectF, offset: QPointF) -> None:
        """The board (in widget units), then the map at ``offset`` and the current zoom."""
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        self._board(painter, board)
        painter.translate(offset)
        painter.scale(self.zoom, self.zoom)
        for lane in self.layout.lanes.values():
            self._lane(painter, lane)
        focus = self.selected or self.hovered
        lit = ancestors(self.roadmap, focus) | {focus} if focus else set()
        self.next_up = next_up(self.roadmap, self.status)
        for edge in self.layout.edges:
            self._edge(painter, edge, lit)
        draw_video_marks(self, painter)
        self._marker(painter, START, "Start")
        self._marker(painter, FORK, "")
        for stage in self.roadmap.stages:
            for node in stage.nodes:
                self._node(painter, node, stage)
        for lane in self.layout.lanes.values():
            self._badge(painter, lane)
        for lane in self.layout.lanes.values():
            draw_fog(self, painter, lane, self.fog.get(lane.stage.id, 0.0))
        self._flag(painter)
        self._trophy(painter)
        for key, t in self.celebrate.items():
            draw_celebration(self, painter, key, t)

    @property
    def titles_shown(self) -> bool:
        """Whether station titles are drawn at this zoom."""
        return self.zoom >= TITLE_ZOOM

    def pt(self, size: float, on_screen: float) -> float:
        """A font size that is at least ``on_screen`` points once zoomed."""
        return max(size, on_screen / self.zoom)

    def _board(self, painter: QPainter, rect: QRectF) -> None:
        painter.setPen(QPen(with_alpha(QColor(Colors.BORDER), 0.8), 1))
        painter.setBrush(with_alpha(QColor(Colors.BG_DARK), 0.92))
        painter.drawRoundedRect(rect, 14, 14)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(with_alpha(QColor(Colors.FG_SECONDARY), 0.09))
        for gx in range(int(rect.left()) + 13, int(rect.right()), 26):
            for gy in range(int(rect.top()) + 13, int(rect.bottom()), 26):
                painter.drawEllipse(QPointF(gx, gy), 1.1, 1.1)

    # ── Lanes ─────────────────────────────────────────────────────────────

    def _lane(self, painter: QPainter, lane: Lane) -> None:
        colour = stage_colour(self.roadmap, lane.stage.id)
        state = self.status.stages.get(lane.stage.id, "locked")
        strength = 0.35 if state == "locked" else 1.0
        chosen = lane.stage.id == self.selected_stage
        painter.setPen(QPen(with_alpha(colour, 0.95 if chosen else 0.32 * strength), 2.4 if chosen else 1.2))
        painter.setBrush(with_alpha(colour, (0.10 if state == "complete" else 0.06) * strength))
        painter.drawRoundedRect(lane.rect, 16, 16)
        clip = QPainterPath()
        clip.addRoundedRect(lane.rect, 16, 16)
        painter.save()
        painter.setClipPath(clip, Qt.ClipOperation.IntersectClip)
        draw_art(painter, lane.stage.art, lane.rect, with_alpha(colour, 0.11 * strength))
        painter.restore()

        title_font = make_font(Fonts.FAMILY_HEADINGS, self.pt(Fonts.SIZE_NORMAL, 11), bold=True)
        note_font = make_font(Fonts.FAMILY_UI, self.pt(Fonts.SIZE_SMALL, 9))
        title_metrics, note_metrics = QFontMetricsF(title_font), QFontMetricsF(note_font)
        header = QRectF(
            lane.rect.left() + 16,
            lane.rect.top() + 8,
            lane.rect.width() - 32,
            max(24.0, title_metrics.height()),
        )
        title = lane.stage.title
        side = title_metrics.height() * 0.95
        if title_metrics.horizontalAdvance(title) + side * 1.4 <= header.width():
            icon = QRectF(header.left(), header.center().y() - side / 2, side, side)
            if draw_icon(painter, lane.stage.icon, icon, with_alpha(colour, 0.55 + 0.45 * strength)):
                header.setLeft(icon.right() + side * 0.4)
        title = title_metrics.elidedText(title, Qt.TextElideMode.ElideRight, header.width())
        painter.setFont(title_font)
        painter.setPen(with_alpha(colour, 0.55 + 0.45 * strength))
        painter.drawText(header, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)

        glyph, note = self._lane_note(lane.stage, state)
        painter.setFont(note_font)
        ink = with_alpha(QColor(Colors.FG_SECONDARY), 0.6 + 0.4 * strength)
        side = note_metrics.height() * 0.85
        room = header.width() - title_metrics.horizontalAdvance(title) - 16
        width = note_metrics.horizontalAdvance(note) + (side * 1.3 if glyph else 0.0)
        if width <= room:
            box = QRectF(header.right() - width, header.top(), width, header.height())
        elif lane.stage.kind == "capstone":  # the narrow capstone keeps a line under its title
            box = QRectF(header.left(), header.bottom(), header.width(), note_metrics.height() + 4)
            if width > box.width():  # a lock alone says more than "afte…"
                note = ""
        else:
            box = QRectF(header.right() - room, header.top(), room, header.height())
            note = note_metrics.elidedText(note, Qt.TextElideMode.ElideRight, room - side * 1.3)
            if room < 40:
                return
        if glyph:
            mark = QRectF(box.left(), box.center().y() - side / 2, side, side)
            draw_icon(painter, glyph, mark, ink)
            box.setLeft(mark.right() + side * 0.3)
        painter.setPen(ink)
        painter.drawText(box, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, note)

    def _lane_note(self, stage: Stage, state: str) -> tuple[str, str]:
        """The glyph (if any) and text beside a lane's title."""
        if state == "locked":
            return LOCK, self.needs_text(stage)
        if state == "complete":
            return CHECK, "complete"
        if not any(n.status == "ready" for n in stage.nodes):
            return "", "coming soon"
        done = sum(1 for n in stage.nodes if self.status.nodes.get(n.id) == "done")
        return "", f"{done} of {len(stage.nodes)} done"

    def needs_text(self, stage: Stage) -> str:
        names = [s.title for s in (self.roadmap.stage(r) for r in stage.requires) if s is not None]
        if len(names) > 2:
            return "after the three tracks" if len(names) == 3 else f"after {len(names)} stages"
        return "after " + " and ".join(names) if names else "locked"

    # ── Lines ─────────────────────────────────────────────────────────────

    def _edge(self, painter: QPainter, edge: Edge, lit: set[str]) -> None:
        a, b = self.layout.points.get(edge.source), self.layout.points.get(edge.target)
        if a is None or b is None:
            return
        ra = self.layout.radius(edge.source, self.roadmap)
        rb = self.layout.radius(edge.target, self.roadmap)
        start = a if edge.source.startswith("entry:") else QPointF(a.x() + ra, a.y())
        end = b if edge.target.startswith("entry:") else QPointF(b.x() - rb, b.y())
        path = QPainterPath(start)
        dx = max(30.0, (end.x() - start.x()) / 2)
        path.cubicTo(QPointF(start.x() + dx, start.y()), QPointF(end.x() - dx, end.y()), end)

        target_stage = self.layout.stage_of.get(edge.target) or edge.target.split(":", 1)[-1]
        colour = QColor(Colors.ACCENT_WARNING) if edge.target == TROPHY else stage_colour(self.roadmap, target_stage)
        pen = self._edge_pen(edge, colour, lit, same_row=abs(a.y() - b.y()) < 1)
        if pen is None:
            return
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if self._is_done(edge.source) and self._state_of(edge.target) == "done":
            glow = QPen(with_alpha(colour, 0.16), 11)  # the travelled path glows
            glow.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(glow)
            painter.drawPath(path)
        painter.setPen(pen)
        painter.drawPath(path)
        if edge.target == self.next_up and self._is_done(edge.source):
            draw_comet(painter, path, colour, self.travel)

    def _edge_pen(self, edge: Edge, colour: QColor, lit: set[str], same_row: bool) -> QPen | None:
        """How a line is drawn, or None to leave it out: what can be done next stands out."""
        source_done = self._is_done(edge.source)
        target_state = self._state_of(edge.target)
        style = Qt.PenStyle.SolidLine
        if edge.source in lit and edge.target in lit:
            pen_colour, width = with_alpha(colour, 1.0), 3.6
            if edge.kind == "cross" or target_state == "planned":
                style = Qt.PenStyle.DashLine
        elif edge.kind == "cross":
            return None  # a link between tracks shows only for the station in focus
        elif source_done and target_state == "done":
            pen_colour, width = with_alpha(colour, 0.95), 3.0
        elif source_done or target_state in ("available", "in_progress"):
            pen_colour, width = with_alpha(colour, 0.6), 2.4
        elif target_state == "planned":
            grey = QColor(Colors.FG_SECONDARY)
            pen_colour, width = with_alpha(grey, 0.2 if same_row else 0.09), 1.6
            style = Qt.PenStyle.DotLine
        else:
            pen_colour, width = with_alpha(QColor(Colors.FG_SECONDARY), 0.24), 2.0
        pen = QPen(pen_colour, width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setStyle(style)
        return pen

    def _is_done(self, key: str) -> bool:
        if key == START:
            return True
        if key == FORK:
            return all(self.status.stages.get(s.id) == "complete" for s in self.roadmap.stages if s.kind == "trunk")
        if key.startswith("entry:"):
            return self.status.stages.get(key.split(":", 1)[1]) in ("open", "complete")
        if key.startswith("badge:"):
            return self.status.stages.get(key.split(":", 1)[1]) == "complete"
        return self.status.nodes.get(key) == "done"

    def _state_of(self, key: str) -> str:
        if key in self.status.nodes:
            return self.status.nodes[key]
        if key.startswith(("entry:", "badge:")):
            state = self.status.stages.get(key.split(":", 1)[1], "locked")
            return {"complete": "done", "open": "available"}.get(state, "locked")
        if key == TROPHY:
            return "done" if self.status.complete else "locked"
        return "locked"

    def _marker(self, painter: QPainter, key: str, label: str) -> None:
        p = self.layout.points.get(key)
        if p is None:
            return
        colour = QColor(Colors.ACCENT_PRIMARY)
        painter.setPen(QPen(colour, 2))
        painter.setBrush(QColor(Colors.BG_DARKEST))
        painter.drawEllipse(p, 7, 7)
        painter.setBrush(colour)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(p, 3, 3)
        if label:
            font = make_font(Fonts.FAMILY_UI, self.pt(Fonts.SIZE_SMALL, 9), bold=True)
            painter.setFont(font)
            painter.setPen(QColor(Colors.FG_SECONDARY))
            box = QRectF(p.x() - 50, p.y() + 12, 100, QFontMetricsF(font).height())
            painter.drawText(box, Qt.AlignmentFlag.AlignHCenter, label)

    # ── Stations ──────────────────────────────────────────────────────────

    def _station_path(self, node: Node, centre: QPointF, r: float, capstone: bool) -> QPainterPath:
        path = QPainterPath()
        if capstone:
            corners = [
                QPointF(
                    centre.x() + r * math.cos(math.pi / 3 * i),
                    centre.y() + r * math.sin(math.pi / 3 * i),
                )
                for i in range(6)
            ]
            path.addPolygon(QPolygonF(corners))
            path.closeSubpath()
        elif node.kind == "challenge":
            s = r * 0.92
            path.addRoundedRect(QRectF(-s, -s, 2 * s, 2 * s), 7, 7)
            path = QTransform().rotate(45).map(path).translated(centre)
        else:
            path.addEllipse(centre, r, r)
        return path

    def _node(self, painter: QPainter, node: Node, stage: Stage) -> None:
        centre = self.layout.points.get(node.id)
        if centre is None:
            return
        state = self.status.nodes.get(node.id, "locked")
        capstone = stage.kind == "capstone"
        r = self.layout.radius(node.id, self.roadmap) + (2.5 if node.id == self.hovered else 0.0)
        colour = stage_colour(self.roadmap, stage.id)
        painter.save()
        if state == "planned" and node.id not in (self.selected, self.hovered):
            painter.setOpacity(PLANNED_OPACITY)
        self._station(painter, node, centre, r, colour, state, capstone)
        self._glyph(painter, node, centre, r, colour, state, capstone)
        self._corner(painter, centre, r, state)
        if self.titles_shown:
            self._title(painter, node, centre, r, state)
        else:
            self._short(painter, node, centre, r, state)
        painter.restore()

    def _glyph(
        self,
        painter: QPainter,
        node: Node,
        centre: QPointF,
        r: float,
        colour: QColor,
        state: str,
        capstone: bool,
    ) -> None:
        """The module's icon for the station, or its code when it has none."""
        if state == "done":
            ink = QColor(Colors.BG_DARKEST)
        elif state in ("available", "in_progress"):
            ink = colour.lighter(120)
        else:
            ink = with_alpha(QColor(Colors.FG_SECONDARY), 0.9)
        side = r * (1.05 if capstone or node.kind == "challenge" else 1.2)
        rect = QRectF(centre.x() - side / 2, centre.y() - side / 2, side, side)
        if not draw_icon(painter, node.icon, rect, ink):
            self._code(painter, node, centre, r, colour, state, capstone)

    def _short(self, painter: QPainter, node: Node, centre: QPointF, r: float, state: str) -> None:
        """The short name under a station, when the map is too small for its title."""
        focus = node.id in (self.selected, self.hovered, self.next_up)
        label = node.short or node.code or node.title
        width = COL_W - 16  # a gap between neighbours' names
        font = make_font(Fonts.FAMILY_UI, self.pt(Fonts.SIZE_SMALL - 1, 8), bold=focus)
        metrics = QFontMetricsF(font)
        longest = max((metrics.horizontalAdvance(word) for word in label.split()), default=0.0)
        if longest > width:  # a long word: a slightly smaller font rather than a cut word
            font.setPointSizeF(font.pointSizeF() * max(0.6, 0.95 * width / longest))
            metrics = QFontMetricsF(font)
        alpha = {"locked": 0.75, "planned": 0.6}.get(state, 0.95)
        painter.setFont(font)
        painter.setPen(with_alpha(QColor(Colors.FG_PRIMARY), alpha))
        y = centre.y() + r + 6
        for text in wrap(label, metrics, width, 2):
            box = QRectF(centre.x() - width / 2, y, width, metrics.lineSpacing())
            painter.drawText(box, Qt.AlignmentFlag.AlignHCenter, text)
            y += metrics.lineSpacing()

    def _flag(self, painter: QPainter) -> None:
        """A tag on the suggested station's shoulder: where to go next."""
        centre = self.layout.points.get(self.next_up)
        stage = self.roadmap.stage_of(self.next_up)
        if centre is None or stage is None:
            return
        colour = stage_colour(self.roadmap, stage.id)
        text = "CONTINUE" if self.status.nodes.get(self.next_up) == "in_progress" else "NEXT"
        font = make_font(Fonts.FAMILY_UI, self.pt(Fonts.SIZE_SMALL - 2, 7.5), bold=True)
        metrics = QFontMetricsF(font)
        w, h = metrics.horizontalAdvance(text) + metrics.height(), metrics.height() * 1.35
        r = self.layout.radius(self.next_up, self.roadmap)
        pill = QRectF(centre.x() + r * 0.35, centre.y() - r * 0.55 - h, w, h)
        lane = self.layout.lanes.get(stage.id)
        if lane is not None and pill.right() > lane.rect.right() - 6:  # keep it inside the lane
            pill.moveRight(max(lane.rect.right() - 6, centre.x() + w / 2))
        painter.setPen(QPen(QColor(Colors.BG_DARKEST), 2))
        painter.setBrush(colour)
        painter.drawRoundedRect(pill, h / 2, h / 2)
        painter.setFont(font)
        painter.setPen(QColor(Colors.BG_DARKEST))
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)

    def _station(
        self,
        painter: QPainter,
        node: Node,
        centre: QPointF,
        r: float,
        colour: QColor,
        state: str,
        capstone: bool,
    ) -> None:
        if node.id == self.next_up:
            glow = 0.5 + 0.5 * math.sin(self.phase)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(with_alpha(colour, 0.10 + 0.14 * glow))
            painter.drawPath(self._station_path(node, centre, r + 7 + 3 * glow, capstone))
        if node.id == self.selected:
            painter.setPen(QPen(with_alpha(QColor(Colors.FG_PRIMARY), 0.9), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(self._station_path(node, centre, r + 6, capstone))
        if state == "done":
            painter.setPen(QPen(colour.darker(115), 2))
            painter.setBrush(colour)
        elif state in ("available", "in_progress"):
            painter.setPen(QPen(colour, 3))
            painter.setBrush(mix(QColor(Colors.BG_DARKEST), colour, 0.16))
        elif state == "planned":
            pen = QPen(with_alpha(QColor(Colors.FG_SECONDARY), 0.45), 1.6)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(with_alpha(QColor(Colors.BG_MEDIUM), 0.7))
        else:
            painter.setPen(QPen(with_alpha(QColor(Colors.FG_SECONDARY), 0.35), 1.6))
            painter.setBrush(QColor(Colors.BG_MEDIUM))
        painter.drawPath(self._station_path(node, centre, r, capstone))
        if state == "in_progress":
            arc = QPen(QColor(Colors.FG_PRIMARY), 3)
            arc.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(arc)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            box = QRectF(centre.x() - r - 4, centre.y() - r - 4, 2 * r + 8, 2 * r + 8)
            painter.drawArc(box, 90 * 16, int(-360 * 16 * self.status.fractions.get(node.id, 0.0)))

    def _code(
        self,
        painter: QPainter,
        node: Node,
        centre: QPointF,
        r: float,
        colour: QColor,
        state: str,
        capstone: bool,
    ) -> None:
        code = node.code or (node.title[:2].upper() if node.title else "?")
        painter.setFont(make_font(Fonts.FAMILY_HEADINGS, self.pt(15 if capstone else 11, 8.5), bold=True))
        if state == "done":
            painter.setPen(QColor(Colors.BG_DARKEST))
        elif state in ("available", "in_progress"):
            painter.setPen(colour.lighter(115))
        else:
            painter.setPen(with_alpha(QColor(Colors.FG_SECONDARY), 0.75))
        box = QRectF(centre.x() - r - 10, centre.y() - r, 2 * r + 20, 2 * r)
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, code)

    def _corner(self, painter: QPainter, centre: QPointF, r: float, state: str) -> None:
        corner = QPointF(centre.x() + r * 0.78, centre.y() - r * 0.78)
        if state == "done":
            painter.setPen(QPen(QColor(Colors.BG_DARKEST), 1.5))
            painter.setBrush(QColor(Colors.ACCENT_SUCCESS))
            painter.drawEllipse(corner, 8, 8)
            mark = QRectF(corner.x() - 5, corner.y() - 5, 10, 10)
            draw_icon(painter, CHECK, mark, QColor(Colors.BG_DARKEST))
        elif state == "locked" and self.titles_shown:
            painter.setPen(QPen(with_alpha(QColor(Colors.FG_SECONDARY), 0.6), 1.2))
            painter.setBrush(QColor(Colors.BG_DARKEST))
            painter.drawEllipse(corner, 8, 8)
            mark = QRectF(corner.x() - 5.5, corner.y() - 5.5, 11, 11)
            draw_icon(painter, LOCK, mark, QColor(Colors.FG_SECONDARY))

    def _title(self, painter: QPainter, node: Node, centre: QPointF, r: float, state: str) -> None:
        rect = title_rect(centre, r)
        font = make_font(Fonts.FAMILY_UI, Fonts.SIZE_SMALL, bold=node.id in (self.selected, self.hovered))
        metrics = QFontMetricsF(font)
        dim = state in ("locked", "planned")
        painter.setFont(font)
        painter.setPen(with_alpha(QColor(Colors.FG_PRIMARY), 0.55 if dim else 0.95))
        y = rect.top()
        for text in wrap(node.title, metrics, TITLE_W, TITLE_LINES):
            box = QRectF(rect.left(), y, rect.width(), metrics.lineSpacing())
            painter.drawText(box, Qt.AlignmentFlag.AlignHCenter, text)
            y += metrics.lineSpacing()
        meta = "coming soon" if state == "planned" else (f"{node.minutes} min" if node.minutes else "")
        if node.kind == "challenge" and state != "planned":
            meta = "challenge" + (f" · {node.minutes} min" if node.minutes else "")
        if meta:
            painter.setFont(make_font(Fonts.FAMILY_UI, Fonts.SIZE_SMALL - 1))
            painter.setPen(with_alpha(QColor(Colors.FG_SECONDARY), 0.6 if dim else 0.85))
            painter.drawText(QRectF(rect.left(), y + 1, rect.width(), 14), Qt.AlignmentFlag.AlignHCenter, meta)

    # ── Rewards ───────────────────────────────────────────────────────────

    def _badge(self, painter: QPainter, lane: Lane) -> None:
        if lane.badge is None:
            return
        earned = self.status.stages.get(lane.stage.id) == "complete"
        colour = stage_colour(self.roadmap, lane.stage.id)
        self._medal(painter, lane.badge, BADGE_R, colour, earned, lane.stage.icon or MEDAL)
        font = make_font(Fonts.FAMILY_UI, self.pt(Fonts.SIZE_SMALL - 1, 8), bold=True)
        painter.setFont(font)
        painter.setPen(with_alpha(colour, 1.0 if earned else 0.6))
        self._caption(painter, lane.stage.badge, lane.badge, BADGE_R + 6, max(120.0, 70 / self.zoom), font)

    def _trophy(self, painter: QPainter) -> None:
        p = self.layout.points.get(TROPHY)
        if p is None:
            return
        earned = self.status.complete
        gold = QColor(Colors.ACCENT_WARNING)
        if earned:
            glow = 0.5 + 0.5 * math.sin(self.phase)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(with_alpha(gold, 0.15 + 0.15 * glow))
            painter.drawEllipse(p, TROPHY_R + 9, TROPHY_R + 9)
        self._medal(painter, p, TROPHY_R, gold, earned, self.roadmap.icon or CUP)
        font = make_font(Fonts.FAMILY_HEADINGS, self.pt(Fonts.SIZE_SMALL, 9), bold=True)
        painter.setFont(font)
        painter.setPen(gold if earned else with_alpha(gold, 0.7))
        label = self.roadmap.badge or self.roadmap.title
        self._caption(painter, label, p, TROPHY_R + 8, max(130.0, 80 / self.zoom), font)

    def _medal(
        self,
        painter: QPainter,
        p: QPointF,
        r: float,
        colour: QColor,
        earned: bool,
        icon: str,
    ) -> None:
        painter.setPen(QPen(colour if earned else with_alpha(colour, 0.45), 2.5 if r < TROPHY_R else 3))
        painter.setBrush(mix(QColor(Colors.BG_DARKEST), colour, 0.35 if earned else 0.06))
        painter.drawEllipse(p, r, r)
        side = r * 1.1
        ink = QColor(Colors.FG_PRIMARY) if earned else with_alpha(colour, 0.75)
        draw_icon(painter, icon, QRectF(p.x() - side / 2, p.y() - side / 2, side, side), ink)

    def _caption(self, painter: QPainter, text: str, anchor: QPointF, gap: float, width: float, font: QFont) -> None:
        metrics = QFontMetricsF(font)
        line = metrics.lineSpacing()
        for i, part in enumerate(wrap(text, metrics, width, 3)):
            box = QRectF(anchor.x() - width / 2, anchor.y() + gap + i * line, width, line)
            painter.drawText(box, Qt.AlignmentFlag.AlignHCenter, part)
