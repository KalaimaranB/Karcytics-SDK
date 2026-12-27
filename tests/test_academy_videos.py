"""Roadmap videos: a station's optional films, in the manifest and on disk (no Qt)."""

from __future__ import annotations

from pathlib import Path

import pytest

from karcytics_sdk.academy.installed import InstalledRoadmap
from karcytics_sdk.academy.roadmaps import Node, Progress, Roadmap, RoadmapError, Stage, evaluate
from karcytics_sdk.academy.videos import Video, caption_at, read_captions, video_files

PART1 = Video("v1", "How a cytometer sees a cell", 6, "videos/VideoA.qml")


def _roadmap(*videos: Video) -> Roadmap:
    trunk = Stage("trunk", "Fundamentals", kind="trunk", nodes=(Node("f1", "First steps", videos=videos),))
    return Roadmap("map", "Demo", module="demo", stages=(trunk,))


def test_videos_round_trip_through_the_manifest_form() -> None:
    roadmap = _roadmap(PART1, Video("v2", "From numbers to biology", 4, "videos/VideoB.qml"))
    again = Roadmap.from_dict(roadmap.to_dict())
    assert again.node("f1").videos == roadmap.node("f1").videos


def test_a_node_without_videos_writes_no_videos_key() -> None:
    assert "videos" not in Node("f1", "First steps").to_dict()


@pytest.mark.parametrize(
    "scene",
    ["/abs/VideoA.qml", "../VideoA.qml", "videos/../../x.qml", "videos/VideoA.mp4", "C:/x.qml", "videos\\a.qml"],
)
def test_a_scene_outside_the_module_or_not_qml_is_refused(scene: str) -> None:
    data = _roadmap(PART1).to_dict()
    data["stages"][0]["nodes"][0]["videos"][0]["scene"] = scene
    with pytest.raises(RoadmapError):
        Roadmap.from_dict(data)


def test_a_video_id_used_twice_is_a_problem() -> None:
    assert "video id 'v1' is used twice" in _roadmap(PART1, PART1).problems()


def test_videos_never_count_toward_progress() -> None:
    plain, with_video = _roadmap(), _roadmap(PART1)
    progress = Progress(frozenset({"f1"}))
    assert evaluate(plain, progress) == evaluate(with_video, progress)


def test_a_videos_files_sit_beside_its_scene(tmp_path: Path) -> None:
    files = video_files(tmp_path, PART1)
    assert files.scene == tmp_path / "videos" / "VideoA.qml"
    assert files.audio == tmp_path / "videos" / "VideoA.m4a"
    assert files.timeline == tmp_path / "videos" / "VideoA.timeline.json"
    assert files.captions == tmp_path / "videos" / "VideoA.vtt"
    assert files.missing() == [files.scene, files.audio, files.timeline]


def test_an_installed_roadmap_finds_videos_only_when_it_knows_its_folder(tmp_path: Path) -> None:
    roadmap = _roadmap(PART1)
    status = evaluate(roadmap, Progress())
    assert InstalledRoadmap(roadmap, {"demo": "Demo"}, status).video_files(PART1) is None
    found = InstalledRoadmap(roadmap, {"demo": "Demo"}, status, folder=tmp_path).video_files(PART1)
    assert found is not None and found.scene.parent == tmp_path / "videos"


def test_captions_are_read_from_webvtt(tmp_path: Path) -> None:
    vtt = tmp_path / "a.vtt"
    vtt.write_text(
        "WEBVTT\n\n1\n00:00:00.800 --> 00:00:12.105\nImagine a tube.\nOf cells.\n\n"
        "2\n00:01:02.500 --> 00:01:05.000 align:center\nA dot.\n",
        encoding="utf-8",
    )
    captions = read_captions(vtt)
    assert [(c.start, c.end, c.text) for c in captions] == [
        (0.8, 12.105, "Imagine a tube. Of cells."),
        (62.5, 65.0, "A dot."),
    ]
    assert caption_at(captions, 5) == "Imagine a tube. Of cells."
    assert caption_at(captions, 20) == ""
    assert read_captions(tmp_path / "missing.vtt") == []
