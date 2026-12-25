"""The Academy roadmap map and its page (moved from the Hub with the code)."""

from __future__ import annotations

import itertools
import math
from dataclasses import replace

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QPushButton

from karcytics_sdk.academy.installed import InstalledRoadmap, milestones
from karcytics_sdk.academy.roadmaps import Needs, Node, Progress, Roadmap, Stage, evaluate
from karcytics_sdk.plugin.roadmap.ceremony import awards_for
from karcytics_sdk.plugin.roadmap.icons import stencil
from karcytics_sdk.plugin.roadmap.layout import FORK, START, TROPHY, best_rows, layout_map
from karcytics_sdk.plugin.roadmap.map_widget import RoadmapMap
from karcytics_sdk.plugin.roadmap.medal import BadgeShelf, shelf_medals
from karcytics_sdk.plugin.roadmap.paint import MapPainter, next_up
from karcytics_sdk.plugin.roadmap.stage_detail import rule_lines
from karcytics_sdk.plugin.roadmap.view import RoadmapsView


def _roadmap() -> Roadmap:
    trunk = Stage(
        "trunk",
        "Fundamentals",
        kind="trunk",
        nodes=(
            Node("f1", "First steps", code="F1", minutes=50),
            Node("f2", "Second steps", code="F2", requires=("f1",)),
            Node("fx", "Checkpoint", code="FX", kind="challenge", status="planned"),
        ),
        complete_when=Needs((Needs(("f1", "f2")), "fx"), count=1),
    )
    conv = Stage(
        "conv",
        "Conventional",
        requires=("trunk",),
        badge="Specialist",
        badge_icon="🧫",
        nodes=(
            Node("a1", "Clusters", code="A1"),
            Node("a2", "Lens", code="A2", requires=("a1",)),
            Node("a3", "Opinions", code="A3", requires=("a2",)),
            Node("a4", "Reports", code="A4", requires=("a2",)),
            Node(
                "ax1",
                "Who responded",
                code="AX1",
                kind="challenge",
                status="planned",
                requires=("a4",),
            ),
        ),
    )
    spec = Stage(
        "spec",
        "Spectral",
        requires=("trunk",),
        badge="Spectral Specialist",
        nodes=(Node("b1", "Detectors", code="B1", status="planned"),),
    )
    rep = Stage(
        "rep",
        "Reporters",
        requires=("trunk",),
        nodes=(
            Node("c1", "Reporter", code="C1", status="planned"),
            Node("c4", "Proteins", code="C4", status="planned", requires=("c1", "b1")),
        ),
    )
    cap = Stage(
        "cap",
        "Capstone",
        kind="capstone",
        requires=("conv", "spec", "rep"),
        nodes=(Node("case", "The case", code="★", kind="challenge", status="planned"),),
    )
    return Roadmap("demo.expert", "Demo Expert", "demo", stages=(trunk, conv, spec, rep, cap), badge="Expert")


def _entry(done: frozenset[str] = frozenset(), fractions: dict | None = None) -> InstalledRoadmap:
    roadmap = _roadmap()
    status = evaluate(roadmap, Progress(done, fractions or {}))
    return InstalledRoadmap(roadmap, {"demo": "Demo Module"}, status)


def test_layout_places_every_station_without_overlap() -> None:
    roadmap = _roadmap()
    layout = layout_map(roadmap)
    for key in (START, FORK, TROPHY, "badge:conv", "badge:spec"):
        assert key in layout.points
    assert "badge:rep" not in layout.points  # a track without a badge has no badge station
    ids = [n.id for n in roadmap.nodes()]
    assert set(ids) <= set(layout.points)
    for a, b in itertools.combinations(ids, 2):
        pa, pb = layout.points[a], layout.points[b]
        assert math.hypot(pa.x() - pb.x(), pa.y() - pb.y()) > 80, (a, b)
    for node_id in ids:
        lane = layout.lanes[layout.stage_of[node_id]]
        assert lane.rect.contains(layout.points[node_id]), node_id


def test_layout_reads_left_to_right() -> None:
    layout = layout_map(_roadmap())
    x = {k: p.x() for k, p in layout.points.items()}
    assert x[START] < x["f1"] < x["f2"] < x[FORK] < x["a1"] < x["a2"] < x["a3"] < x["case"] < x[TROPHY]
    assert x["fx"] == x["f2"]  # the test-out sits at the trunk's end
    assert x["a3"] == x["a4"]  # siblings share a column, in different rows
    assert layout.points["a3"].y() != layout.points["a4"].y()
    lanes = [layout.lanes[s].rect for s in ("conv", "spec", "rep")]
    assert lanes[0].bottom() < lanes[1].top() and lanes[1].bottom() < lanes[2].top()


def test_layout_lines() -> None:
    edges = {(e.source, e.target, e.kind) for e in layout_map(_roadmap()).edges}
    assert (START, "f1", "joint") in edges
    assert (START, "fx", "joint") in edges  # the test-out path
    assert ("f1", "f2", "flow") in edges
    assert ("b1", "c4", "cross") in edges  # an elective that joins two tracks
    assert ("badge:conv", "case", "joint") in edges
    assert ("case", TROPHY, "joint") in edges
    assert not any(t == "a1" and s == "f2" for s, t, _ in edges)  # reached through the fork instead


def test_clicking_a_station_selects_it(qtbot) -> None:
    entry = _entry(frozenset({"f1"}))
    widget = RoadmapMap()
    qtbot.addWidget(widget)
    widget.set_roadmap(entry.roadmap, entry.status)
    widget.resize(widget.minimumSize())
    picked: list[str] = []
    widget.node_selected.connect(picked.append)
    centre = widget.to_widget(widget.layout_data.points["f2"])
    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton, pos=centre.toPoint())
    assert widget.selected == "f2" and picked == ["f2"]
    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPointF(3, 3).toPoint())
    assert widget.selected == "" and picked[-1] == ""


def test_zoom_scales_the_map_and_hit_testing(qtbot) -> None:
    entry = _entry()
    widget = RoadmapMap()
    qtbot.addWidget(widget)
    widget.set_roadmap(entry.roadmap, entry.status)
    full = widget.minimumSize()
    assert widget.set_zoom(0.5) == 0.5
    assert abs(widget.minimumSize().width() - full.width() / 2) <= 1
    widget.resize(widget.minimumSize())
    assert widget.node_at(widget.to_widget(widget.layout_data.points["a2"])) == "a2"
    assert widget.set_zoom(99) <= 1.5
    assert widget.fit_zoom(full.width() / 2, full.height()) == pytest.approx(0.5, abs=0.01)


def test_the_page_shows_progress_and_details(qtbot) -> None:
    view = RoadmapsView([_entry(frozenset({"f1", "f2"}), {"a1": 0.5})])
    qtbot.addWidget(view)
    view.resize(1300, 800)
    view.show()
    assert view.progress.value() == 2
    assert "2 of 12 done" in view.progress_label.text()
    assert view.map.zoom <= 1.0
    view.map.select("a1")
    texts = " | ".join(label.text() for label in view.detail.findChildren(type(view.title)))
    assert "Clusters" in texts and "In progress · 50%" in texts
    requested: list[tuple[str, str, str]] = []
    view.station_requested.connect(lambda *args: requested.append(args))
    button = view.detail.findChild(QPushButton, "academy_roadmap_open_module")
    assert button is not None
    assert button.text() == "Continue course"
    button.click()
    assert requested == [("demo", "course", "a1")]


def test_planned_and_locked_stations_offer_no_button(qtbot) -> None:
    view = RoadmapsView([_entry()])
    qtbot.addWidget(view)
    for node_id in ("b1", "a1"):  # planned, locked
        view.map.select(node_id)
        assert view.detail.findChild(QPushButton, "academy_roadmap_open_module") is None


def test_focus_zooms_in_on_a_station(qtbot) -> None:
    view = RoadmapsView([_entry()])
    qtbot.addWidget(view)
    view.resize(900, 600)
    view.show()
    view.zoom_fit()
    view.focus_node("a3")
    assert view.map.zoom >= 1.0
    assert view.map.selected == "a3"


CIRCLE = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9" fill="#000"/></svg>'


def test_next_up_prefers_the_course_in_progress() -> None:
    roadmap = _roadmap()
    assert next_up(roadmap, evaluate(roadmap, Progress())) == "f1"
    started = Progress(completed=frozenset({"f1"}), fractions={"a1": 0.5})
    assert next_up(roadmap, evaluate(roadmap, started)) == "f2"
    in_progress = Progress(completed=frozenset({"f1"}), fractions={"f2": 0.5})
    assert next_up(roadmap, evaluate(roadmap, in_progress)) == "f2"


def test_an_icon_is_a_stencil_in_the_given_colour(qapp) -> None:
    image = stencil(CIRCLE, 32, QColor("#ff0000").rgba())
    assert image is not None
    centre = image.pixelColor(16, 16)
    assert (centre.red(), centre.green(), centre.alpha()) == (255, 0, 255)
    assert image.pixelColor(0, 0).alpha() == 0
    assert stencil("<svg broken", 32, 0xFFFFFFFF) is None


def test_lines_between_tracks_show_only_for_the_station_in_focus() -> None:
    roadmap = _roadmap()
    status = evaluate(roadmap, Progress())
    painter = MapPainter(roadmap, status, layout_map(roadmap))
    cross = next(e for e in painter.layout.edges if e.kind == "cross")
    colour = QColor("#00ff00")
    assert painter._edge_pen(cross, colour, set(), same_row=False) is None
    lit = {cross.source, cross.target}
    pen = painter._edge_pen(cross, colour, lit, same_row=False)
    assert pen is not None and pen.style() == Qt.PenStyle.DashLine


def test_the_map_paints_icons_and_short_names(qtbot) -> None:
    roadmap = _roadmap()
    stages = tuple(
        replace(s, icon=CIRCLE, nodes=tuple(replace(n, icon=CIRCLE, short="Short") for n in s.nodes))
        for s in roadmap.stages
    )
    roadmap = replace(roadmap, stages=stages)
    widget = RoadmapMap()
    qtbot.addWidget(widget)
    widget.set_roadmap(roadmap, evaluate(roadmap, Progress()))
    for zoom in (0.4, 1.0):
        widget.set_zoom(zoom)
        assert not widget.grab().isNull()


def test_clicking_a_track_shows_the_stage_and_its_stations(qtbot) -> None:
    view = RoadmapsView([_entry(frozenset({"f1", "f2"}))])
    qtbot.addWidget(view)
    view.resize(1300, 800)
    view.show()
    lane = view.map.layout_data.lanes["conv"].rect
    corner = view.map.to_widget(QPointF(lane.left() + 6, lane.bottom() - 6))
    qtbot.mouseClick(view.map, Qt.MouseButton.LeftButton, pos=corner.toPoint())
    assert view.map.selected_stage == "conv" and view.detail.stage_id == "conv"
    texts = " | ".join(label.text() for label in view.detail.findChildren(type(view.title)))
    assert "Conventional" in texts and "TO COMPLETE IT" in texts and "Earns Specialist" in texts
    stations = view.detail.findChildren(QPushButton, "academy_stage_station")
    assert [b.text().split("  ")[0] for b in stations] == ["A1", "A2", "A3", "A4", "AX1"]
    stations[1].click()
    assert view.map.selected == "a2" and view.detail.node_id == "a2"


def test_a_completion_rule_reads_as_words() -> None:
    entry = _entry(frozenset({"f1"}))
    trunk = entry.roadmap.stage("trunk")
    assert trunk is not None
    assert rule_lines(entry.roadmap, entry.status, trunk.rule) == [(False, "One of (F1, F2), FX")]
    conv = entry.roadmap.stage("conv")
    assert conv is not None
    lines = rule_lines(entry.roadmap, evaluate(entry.roadmap, Progress(frozenset({"a1"}))), conv.rule)
    assert lines[0] == (True, "A1  Clusters") and lines[1] == (False, "A2  Lens")


def test_locked_tracks_are_fogged_until_looked_at(qtbot) -> None:
    entry = _entry()
    widget = RoadmapMap()
    qtbot.addWidget(widget)
    widget.set_roadmap(entry.roadmap, entry.status)
    assert widget.motion.fog_level("trunk") == 0 and widget.motion.fog_level("conv") == 1
    widget.select_stage("conv")
    for _ in range(30):
        widget._on_pulse()
    assert widget.motion.fog_level("conv") < 0.01 and widget.motion.fog_level("spec") == 1
    widget.celebrate(["f1", "badge:trunk"])
    assert list(widget.motion.bursts) == ["f1", "badge:trunk"]
    widget.resize(widget.minimumSize())
    assert not widget.grab().isNull()


class _Seen:
    """An in-memory milestone store (the Hub keeps its own in a file)."""

    def __init__(self) -> None:
        self.seen: dict[str, list[str]] = {}

    def news(self, entry: InstalledRoadmap) -> list[str]:
        known = self.seen.get(entry.roadmap.id)
        return [] if known is None else [m for m in milestones(entry) if m not in known]

    def mark_seen(self, entry: InstalledRoadmap) -> None:
        self.seen[entry.roadmap.id] = milestones(entry)


def test_a_new_badge_plays_its_award_then_the_map_bursts(qtbot) -> None:
    seen = _Seen()
    seen.mark_seen(_entry(frozenset({"f1"})))
    view = RoadmapsView([_entry(frozenset({"f1", "f2"}))], seen=seen)
    qtbot.addWidget(view)
    view.resize(1300, 800)
    view.show()
    ceremony = view.ceremony
    assert ceremony.isVisible() and ceremony.remaining == 1
    assert ceremony.current is not None and ceremony.current.kicker == "FUNDAMENTALS COMPLETE"
    assert list(view.map.motion.bursts) == []  # the map waits for the award to close
    qtbot.mouseClick(ceremony, Qt.MouseButton.LeftButton)  # too soon: ignored
    assert ceremony.remaining == 1
    for _ in range(60):
        ceremony._tick()
    assert not ceremony.grab().isNull()
    qtbot.mouseClick(ceremony, Qt.MouseButton.LeftButton)
    assert not ceremony.isVisible()
    assert list(view.map.motion.bursts) == ["f2", "badge:trunk"]
    assert seen.news(_entry(frozenset({"f1", "f2"}))) == []


def test_without_a_seen_store_nothing_is_celebrated(qtbot) -> None:
    view = RoadmapsView([_entry(frozenset({"f1", "f2"}))])
    qtbot.addWidget(view)
    view.show()
    assert not view.ceremony.isVisible() and not view.map.motion.bursts


def test_awards_for_badges_and_the_trophy() -> None:
    entry = _entry(frozenset({"f1", "f2", "a1", "a2", "a3", "a4"}))
    awards = awards_for(entry, ["a4", "badge:conv", "trophy"])
    assert [a.title for a in awards] == ["Specialist", "Expert"]
    assert awards[0].kicker == "BADGE EARNED" and awards[1].trophy


def test_the_shelf_shows_earned_medals(qtbot) -> None:
    medals = shelf_medals(_entry(frozenset({"f1", "f2"})))
    assert [(m.name, m.earned) for m in medals] == [
        ("Fundamentals complete", True),
        ("Specialist", False),
        ("Spectral Specialist", False),
        ("Expert", False),
    ]
    shelf = BadgeShelf(medals)
    qtbot.addWidget(shelf)
    shelf.resize(260, shelf.heightForWidth(260))
    assert shelf.medal_at(shelf.centre(1)) == 1 and shelf.medal_at(QPointF(-50, -50)) == -1
    assert not shelf.grab().isNull()


def test_a_row_cap_trades_height_for_width_and_keeps_order() -> None:
    roadmap = _roadmap()
    natural = layout_map(roadmap)
    flat = layout_map(roadmap, max_rows=1)
    assert flat.width > natural.width and flat.height < natural.height
    for stage in roadmap.stages:
        ys = {round(flat.points[n.id].y()) for n in stage.nodes}
        assert len(ys) == 1  # one row per stage
        for node in stage.nodes:
            for r in node.requires:
                if flat.stage_of.get(r) == stage.id:
                    assert flat.points[r].x() < flat.points[node.id].x()


def test_fit_picks_the_layout_for_the_window_shape() -> None:
    roadmap = _roadmap()
    assert best_rows(roadmap, 4000, 500) == 1  # very wide: one long row each
    assert best_rows(roadmap, 600, 2000) is None  # tall: the roadmap's own shape
