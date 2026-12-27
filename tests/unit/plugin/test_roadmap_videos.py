"""Roadmap videos on the map and in the panel: marks before a station, watched ticks, playing."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import QPushButton

from karcytics_sdk.academy.installed import InstalledRoadmap
from karcytics_sdk.academy.roadmaps import Node, Progress, Roadmap, Stage, evaluate
from karcytics_sdk.academy.videos import Video, video_files
from karcytics_sdk.plugin.roadmap.map_widget import RoadmapMap
from karcytics_sdk.plugin.roadmap.player import FolderOnly
from karcytics_sdk.plugin.roadmap.video_marks import mark_text, video_marks
from karcytics_sdk.plugin.roadmap.view import RoadmapsView

PART1 = Video("v1", "How a cytometer sees a cell", 6, "videos/VideoA.qml")
PART2 = Video("v2", "From numbers to biology", 4, "videos/VideoB.qml")


def _entry(folder: Path | None = None) -> InstalledRoadmap:
    trunk = Stage(
        "trunk",
        "Fundamentals",
        kind="trunk",
        nodes=(Node("f1", "First steps", code="F1", videos=(PART1, PART2)), Node("f2", "Next", requires=("f1",))),
    )
    roadmap = Roadmap("map", "Demo", module="demo", stages=(trunk,))
    return InstalledRoadmap(roadmap, {"demo": "Demo Module"}, evaluate(roadmap, Progress()), folder=folder)


class Watched:
    def __init__(self) -> None:
        self.ids: set[str] = set()

    def watched(self, video_id: str) -> bool:
        return video_id in self.ids

    def mark_watched(self, video_id: str) -> None:
        self.ids.add(video_id)


def test_a_stations_videos_stack_on_the_path_just_before_it() -> None:
    entry = _entry()
    map_ = RoadmapMap()
    map_.set_roadmap(entry.roadmap, entry.status)
    marks = video_marks(entry.roadmap, map_.layout_data)
    centre = map_.layout_data.points["f1"]
    assert [m.video.id for m in marks] == ["v1", "v2"]
    for mark in marks:
        assert mark.rect.right() < centre.x()  # left of the station, on the line into it
    assert marks[0].rect.bottom() < centre.y() < marks[1].rect.top()  # the line runs between them
    assert not marks[0].rect.intersects(marks[1].rect)


def test_a_mark_says_its_length_and_whether_it_was_watched() -> None:
    assert mark_text(PART1, watched=False) == "▶ 6 min"
    assert mark_text(PART1, watched=True) == "✓ 6 min"


def test_clicking_a_mark_asks_for_that_video_and_selects_its_station(qtbot) -> None:
    entry = _entry()
    map_ = RoadmapMap()
    qtbot.addWidget(map_)
    map_.set_roadmap(entry.roadmap, entry.status)
    map_.resize(map_.minimumSize())
    asked: list[tuple[str, str]] = []
    map_.video_requested.connect(lambda node, video: asked.append((node, video)))
    second = map_.videos.marks[1]
    qtbot.mouseClick(map_, Qt.MouseButton.LeftButton, pos=map_.to_widget(second.rect.center()).toPoint())
    assert asked == [("f1", "v2")]
    assert map_.selected == "f1"


def test_the_panel_lists_videos_under_watch_first_and_ticks_watched_ones(qtbot) -> None:
    watched = Watched()
    watched.ids.add("v1")
    view = RoadmapsView([_entry()], watched=watched)
    qtbot.addWidget(view)
    view.map.select("f1")
    buttons = [b for b in view.detail.findChildren(QPushButton) if b.objectName() == "academy_roadmap_video"]
    assert [b.text() for b in buttons] == [
        "✓  How a cytometer sees a cell · 6 min",
        "▶  From numbers to biology · 4 min",
    ]
    assert view.watched_ids() == frozenset({"v1"})


def test_without_sound_a_module_sends_the_learner_to_the_hub(qtbot, monkeypatch) -> None:
    monkeypatch.setattr("karcytics_sdk.plugin.roadmap.view.can_play", lambda: False)
    view = RoadmapsView([_entry()], watched=Watched())
    qtbot.addWidget(view)
    said: list[str] = []
    view.say = said.append  # type: ignore[method-assign]
    view.play_video("f1", "v1")
    assert view.player is None
    assert said and "from the Karcytics Hub" in said[0]


def test_a_video_that_isnt_installed_says_so_instead_of_playing(qtbot, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("karcytics_sdk.plugin.roadmap.view.can_play", lambda: True)
    view = RoadmapsView([_entry(folder=tmp_path)], watched=Watched())
    qtbot.addWidget(view)
    said: list[str] = []
    view.say = said.append  # type: ignore[method-assign]
    view.play_video("f1", "v1")
    assert view.player is None
    assert said and "isn't installed with Demo Module" in said[0]


def test_watching_to_the_end_is_remembered_and_shown(qtbot) -> None:
    watched = Watched()
    view = RoadmapsView([_entry()], watched=watched)
    qtbot.addWidget(view)
    view._on_watched("v2")
    assert watched.ids == {"v2"}
    assert view.watched_ids() == frozenset({"v2"})


def test_a_scene_may_load_only_its_own_folder(tmp_path: Path) -> None:
    guard = FolderOnly(tmp_path / "videos")
    (tmp_path / "videos").mkdir()
    assert guard.allows(QUrl.fromLocalFile(str(tmp_path / "videos" / "Scene.qml")))
    assert not guard.allows(QUrl.fromLocalFile(str(tmp_path / "secret.txt")))
    assert not guard.allows(QUrl.fromLocalFile(str(tmp_path / "videos" / ".." / "secret.txt")))
    assert not guard.allows(QUrl("https://example.com/x.js"))
    assert guard.allows(QUrl("qrc:/qt-project.org/imports/QtQuick/qmldir"))
    assert guard.intercept(QUrl("https://example.com/x.js"), FolderOnly.DataType.UrlString).isEmpty()


def test_a_seek_is_not_undone_by_a_position_report_from_before_it(qtbot, tmp_path: Path) -> None:
    from karcytics_sdk.plugin.roadmap.player import VideoPlayer, can_play

    if not can_play():
        pytest.skip("no QtMultimedia here")
    folder = tmp_path / "videos"
    folder.mkdir()
    (folder / "VideoA.qml").write_text("import QtQuick\nItem { property real t: 0; property var tl }\n")
    (folder / "VideoA.timeline.json").write_text('{"duration": 100}')
    (folder / "VideoA.m4a").write_bytes(b"")
    said: list[str] = []
    player = VideoPlayer(PART1, video_files(tmp_path, PART1), on_watched=said.append)
    qtbot.addWidget(player)
    player._seek_to(50_000)
    player._on_position(1_000)  # the narration hadn't got there yet
    assert player.t == pytest.approx(50.0, abs=0.3)
    player._on_position(50_200)  # landed
    player._on_position(96_000)  # and played on, near the end
    assert said == ["v1"]
