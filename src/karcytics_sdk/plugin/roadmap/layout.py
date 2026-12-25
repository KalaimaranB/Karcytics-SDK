"""Where everything on a roadmap map goes, from the roadmap alone (no painting, so it can be tested).

Left to right: a start marker, the trunk's stations, a fork, one lane per track (stacked), each
lane's badge at its end, the capstone, and the roadmap's trophy. Inside a stage a node's column is
how deep it sits in that stage's chain of prerequisites, and nodes sharing a column stack in rows,
each as close as possible to its prerequisites' row. A challenge that needs nothing in its stage
(a trunk's test-out) sits at the stage's end, reached straight from the start.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF

from ...academy.roadmaps import Roadmap, Stage

COL_W = 150.0  # between columns
ROW_H = 126.0  # between rows of a lane
NODE_R = 27.0
CAPSTONE_R = 34.0
BADGE_R = 19.0
TROPHY_R = 30.0
LANE_HEADER = 38.0  # a lane's title line
CAPSTONE_HEADER = 58.0  # a capstone lane is narrow: its note goes on a second line
LANE_BOTTOM = 22.0  # below a lane's last row of titles
LANE_PAD = 26.0  # inside a lane, before the first column and after the badge
LANE_GAP = 22.0
MARGIN = 28.0
GAP = 84.0  # between the big parts: start, trunk, fork, lanes, capstone, trophy
TITLE_RAISE = 14.0  # stations sit a little above their row's middle, to leave room for the title

START = "__start__"
FORK = "__fork__"
TROPHY = "__trophy__"


@dataclass
class Edge:
    """A line on the map. ``kind`` is "flow" (along a stage), "cross" (another track) or "joint"."""

    source: str
    target: str
    kind: str = "flow"


@dataclass
class Lane:
    """A stage's band: its rectangle, its badge station and where lines enter it."""

    stage: Stage
    rect: QRectF
    rows: int
    badge: QPointF | None = None
    entry: QPointF | None = None


@dataclass
class MapLayout:
    """Where everything goes, in map coordinates."""

    width: float = 0.0
    height: float = 0.0
    points: dict[str, QPointF] = field(default_factory=dict)  # node ids and the markers above
    lanes: dict[str, Lane] = field(default_factory=dict)  # by stage id
    edges: list[Edge] = field(default_factory=list)
    stage_of: dict[str, str] = field(default_factory=dict)  # node id -> stage id

    def radius(self, key: str, roadmap: Roadmap) -> float:
        """How big the thing at ``key`` is drawn."""
        if key in (START, FORK):
            return 7.0
        if key == TROPHY:
            return TROPHY_R
        if key.startswith("badge:"):
            return BADGE_R
        stage = roadmap.stage(self.stage_of.get(key, ""))
        return CAPSTONE_R if stage is not None and stage.kind == "capstone" else NODE_R


def header_height(stage: Stage) -> float:
    """The height of a stage's title area."""
    return CAPSTONE_HEADER if stage.kind == "capstone" else LANE_HEADER


def _columns(stage: Stage, max_rows: int | None = None) -> dict[str, int]:
    """Each node's column: its depth in the stage's chain of prerequisites.

    With ``max_rows``, a column holds at most that many nodes: the rest move right (and so does
    everything after them), which trades height for width without breaking left-to-right order.
    """
    ids = {n.id for n in stage.nodes}
    parents = {n.id: [r for r in n.requires if r in ids] for n in stage.nodes}
    depth: dict[str, int] = {}

    def _depth(node_id: str, seen: frozenset[str] = frozenset()) -> int:
        if node_id in depth:
            return depth[node_id]
        if node_id in seen:  # a cycle (the manifest reader refuses these; be safe anyway)
            return 0
        found = parents[node_id]
        value = 0 if not found else 1 + max(_depth(p, seen | {node_id}) for p in found)
        depth[node_id] = value
        return value

    for node in stage.nodes:
        _depth(node.id)
    last = max(depth.values(), default=0)
    children = {p for ps in parents.values() for p in ps}
    for node in stage.nodes:
        if node.kind == "challenge" and not parents[node.id] and node.id not in children:
            depth[node.id] = last  # a test-out: at the end of the stage, reached from its start
    if max_rows is None:
        return depth
    order = {n.id: i for i, n in enumerate(stage.nodes)}
    placed: dict[str, int] = {}
    used: dict[int, int] = {}
    for node in sorted(stage.nodes, key=lambda n: (depth[n.id], n.kind != "course", order[n.id])):
        column = max([placed[p] + 1 for p in parents[node.id]] + [0])
        if not parents[node.id]:
            column = max(column, depth[node.id])  # a test-out keeps its place at the end
        while used.get(column, 0) >= max_rows:
            column += 1
        placed[node.id] = column
        used[column] = used.get(column, 0) + 1
    return placed


def _rows(stage: Stage, columns: dict[str, int], max_rows: int | None = None) -> dict[str, int]:
    """Each node's row in its column, near its prerequisites' rows. Courses before challenges."""
    ids = {n.id for n in stage.nodes}
    order = {n.id: i for i, n in enumerate(stage.nodes)}
    rows: dict[str, int] = {}
    for column in sorted(set(columns.values())):
        members = sorted(
            (n for n in stage.nodes if columns[n.id] == column),
            key=lambda n: (n.kind != "course", order[n.id]),
        )
        taken: set[int] = set()
        for node in members:
            placed = [rows[r] for r in node.requires if r in ids and r in rows]
            wanted = round(sum(placed) / len(placed)) if placed else 0
            rows[node.id] = _nearest_free(wanted, taken, max_rows)
            taken.add(rows[node.id])
    return rows


def _nearest_free(wanted: int, taken: set[int], limit: int | None = None) -> int:
    top = 64 if limit is None else limit
    wanted = min(wanted, top - 1)
    for step in range(64):
        for candidate in (wanted - step, wanted + step):
            if 0 <= candidate < top and candidate not in taken:
                return candidate
    return max(taken, default=-1) + 1


class _Builder:
    """Builds a ``MapLayout`` one part at a time, left to right."""

    def __init__(self, roadmap: Roadmap, max_rows: int | None = None) -> None:
        self.roadmap = roadmap
        self.out = MapLayout()
        self.trunks = [s for s in roadmap.stages if s.kind == "trunk"]
        self.tracks = [s for s in roadmap.stages if s.kind == "track"]
        self.capstones = [s for s in roadmap.stages if s.kind == "capstone"]
        self.grid: dict[str, tuple[dict[str, int], dict[str, int]]] = {}
        for stage in roadmap.stages:
            columns = _columns(stage, max_rows)
            self.grid[stage.id] = (columns, _rows(stage, columns, max_rows))
            for node in stage.nodes:
                self.out.stage_of[node.id] = stage.id
        widest = max((self.shape(s)[0] for s in self.tracks), default=0)
        self.track_width = widest * COL_W + 2 * LANE_PAD + 2 * BADGE_R + 40
        self.tracks_height = sum(self.lane_height(s) for s in self.tracks) + LANE_GAP * max(0, len(self.tracks) - 1)
        content = max(
            self.tracks_height,
            max((self.lane_height(s) for s in self.trunks), default=0.0),
            sum(self.lane_height(s) for s in self.capstones),
            ROW_H,
        )
        self.content_height = content
        self.centre_y = MARGIN + content / 2

    def shape(self, stage: Stage) -> tuple[int, int]:
        """Columns and rows a stage uses."""
        columns, rows = self.grid[stage.id]
        return max(columns.values(), default=0) + 1, max(rows.values(), default=0) + 1

    def lane_height(self, stage: Stage) -> float:
        """A stage's band height."""
        return header_height(stage) + self.shape(stage)[1] * ROW_H + LANE_BOTTOM

    def centred_top(self, stage: Stage) -> float:
        """The top that puts a stage's first row on the map's centre line."""
        return self.centre_y - header_height(stage) - 0.5 * ROW_H + TITLE_RAISE

    def place(self, stage: Stage, left: float, top: float) -> Lane:
        """Put a stage's band at (left, top) and its nodes in it."""
        columns, rows = self.grid[stage.id]
        n_cols, n_rows = self.shape(stage)
        width = self.track_width if stage.kind == "track" else n_cols * COL_W + 2 * LANE_PAD
        header = header_height(stage)
        rect = QRectF(left, top, width, header + n_rows * ROW_H + LANE_BOTTOM)
        for node in stage.nodes:
            x = left + LANE_PAD + (columns[node.id] + 0.5) * COL_W
            y = top + header + (rows[node.id] + 0.5) * ROW_H - TITLE_RAISE
            self.out.points[node.id] = QPointF(x, y)
        row0 = top + header + 0.5 * ROW_H - TITLE_RAISE
        lane = Lane(stage, rect, n_rows, entry=QPointF(left, row0))
        if stage.badge and stage.kind == "track":
            lane.badge = QPointF(rect.right() - LANE_PAD - BADGE_R, row0)
            self.out.points[f"badge:{stage.id}"] = lane.badge
        self.out.lanes[stage.id] = lane
        return lane

    def roots(self, stage: Stage) -> list[str]:
        """Nodes that need nothing inside their stage."""
        ids = {n.id for n in stage.nodes}
        return [n.id for n in stage.nodes if not any(r in ids for r in n.requires)]

    def leaves(self, stage: Stage) -> list[str]:
        """Nodes nothing inside their stage needs."""
        ids = {n.id for n in stage.nodes}
        needed = {r for n in stage.nodes for r in n.requires if r in ids}
        return [n.id for n in stage.nodes if n.id not in needed]

    def trunk_part(self, x: float) -> tuple[float, list[str]]:
        """The start marker and the trunks; returns the next x and what leads on."""
        self.out.points[START] = QPointF(x, self.centre_y)
        previous = [START]
        x += GAP * 0.6
        for stage in self.trunks:
            lane = self.place(stage, x, self.centred_top(stage))
            self.out.edges += [Edge(p, n, "joint") for n in self.roots(stage) for p in previous]
            previous = self.leaves(stage)
            x = lane.rect.right() + GAP * 0.5
        if self.tracks or self.capstones:
            self.out.points[FORK] = QPointF(x, self.centre_y)
            self.out.edges += [Edge(p, FORK, "joint") for p in previous]
            previous = [FORK]
            x += GAP * 0.5
        return x, previous

    def track_part(self, x: float, previous: list[str]) -> tuple[float, list[str]]:
        """The track lanes, stacked; returns the next x and what leads on."""
        if not self.tracks:
            return x, previous
        exits: list[str] = []
        top = self.centre_y - self.tracks_height / 2
        for stage in self.tracks:
            lane = self.place(stage, x, top)
            top = lane.rect.bottom() + LANE_GAP
            entry = f"entry:{stage.id}"
            self.out.points[entry] = lane.entry or QPointF(x, lane.rect.top())
            self.out.edges += [Edge(p, entry, "joint") for p in previous]
            self.out.edges += [Edge(entry, n, "joint") for n in self.roots(stage)]
            exits.append(f"badge:{stage.id}" if lane.badge else entry)
        return x + self.track_width + GAP * 0.7, exits

    def capstone_part(self, x: float, exits: list[str]) -> tuple[float, list[str]]:
        """The capstones; returns the next x and what leads to the trophy."""
        if not self.capstones:
            return x + GAP * 0.2, exits
        ends: list[str] = []
        top = self.centre_y - sum(self.lane_height(s) for s in self.capstones) / 2
        for stage in self.capstones:
            lane = self.place(stage, x, self.centred_top(stage) if len(self.capstones) == 1 else top)
            top = lane.rect.bottom() + LANE_GAP
            wanted = [f"badge:{r}" if f"badge:{r}" in self.out.points else f"entry:{r}" for r in stage.requires]
            sources = [w for w in wanted if w in self.out.points] or exits
            self.out.edges += [Edge(s, n, "joint") for n in self.roots(stage) for s in sources]
            ends += self.leaves(stage)
            x = lane.rect.right() + GAP * 0.6
        return x, ends

    def requirement_edges(self) -> None:
        """A line for each prerequisite: along a stage, or across tracks for one from a sibling."""
        for stage in self.roadmap.stages:
            ids = {n.id for n in stage.nodes}
            for node in stage.nodes:
                for r in node.requires:
                    if r in ids:
                        self.out.edges.append(Edge(r, node.id, "flow"))
                    elif r in self.out.stage_of and self.out.stage_of[r] not in stage.requires:
                        self.out.edges.append(Edge(r, node.id, "cross"))

    def build(self) -> MapLayout:
        """Every part, then the trophy and the map's size."""
        x, previous = self.trunk_part(MARGIN + 10)
        x, exits = self.track_part(x, previous)
        x, ends = self.capstone_part(x, exits)
        self.out.points[TROPHY] = QPointF(x + TROPHY_R, self.centre_y)
        self.out.edges += [Edge(e, TROPHY, "joint") for e in ends]
        self.requirement_edges()
        self.out.width = self.out.points[TROPHY].x() + TROPHY_R + MARGIN + 40
        self.out.height = MARGIN * 2 + self.content_height + 10
        return self.out


def layout_map(roadmap: Roadmap, max_rows: int | None = None) -> MapLayout:
    """Place the roadmap's start, stages, badges, capstone and trophy, and list the lines.

    ``max_rows`` caps the rows of every stage (None: as many as its shape needs).
    """
    return _Builder(roadmap, max_rows).build()


def natural_rows(roadmap: Roadmap) -> int:
    """The most rows any stage uses when nothing is capped."""
    return max((max(_rows(s, _columns(s)).values(), default=0) + 1 for s in roadmap.stages), default=1)


def best_rows(roadmap: Roadmap, width: float, height: float) -> int | None:
    """The row cap whose map fits ``width`` × ``height`` at the largest zoom (None: no cap).

    A wide window gets fewer, longer rows; a tall one keeps the natural shape. Near-ties go to
    more rows, which keeps stations closer to what they need.
    """
    natural = natural_rows(roadmap)
    best, best_zoom = None, 0.0
    for rows in range(natural, 0, -1):
        layout = layout_map(roadmap, None if rows == natural else rows)
        zoom = min(width / layout.width, height / layout.height)
        if zoom > best_zoom * 1.04:
            best, best_zoom = (None if rows == natural else rows), zoom
    return best


def ancestors(roadmap: Roadmap, node_id: str) -> set[str]:
    """Every node ``node_id`` needs, directly or through others."""
    found: set[str] = set()
    stack = [node_id]
    while stack:
        node = roadmap.node(stack.pop())
        for r in node.requires if node else ():
            if r not in found:
                found.add(r)
                stack.append(r)
    return found
