"""Videos: short films to watch before a course, shown on the roadmap beside its station.

A video is optional: it never locks or unlocks anything and earns no badge. The map draws a small
"▶ N min" marker on the path just before the station, and the station's panel lists it under
"Watch first (optional)". Once watched, the marker says so.

A video is an animated QML scene, not a movie file, so it stays small: ``scene`` is the scene's
``.qml`` file, relative to the roadmap manifest's folder. Beside it, by the same stem, are its
narration (``.m4a``), its timeline (``.timeline.json``, handed to the scene as ``tl``) and its
captions (``.vtt``). The scene is a pure function of its ``t`` property (seconds), which the player
drives from the narration's position.

    Node("flow_course_1_fundamentals", videos=(
        Video("flow_video_part1", "How a cytometer sees a cell", 6, "videos/VideoA.qml"),
    ))
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from ._fields import RoadmapError, _text, _whole

if TYPE_CHECKING:
    from .roadmaps import Roadmap

MAX_VIDEOS = 4  # before one station


@dataclass(frozen=True)
class Video:
    """A film to watch before a station: an id (unique on the roadmap), a title, its length, its scene."""

    id: str
    title: str
    minutes: int
    scene: str  # the .qml file, relative to the manifest's folder (forward slashes)

    def to_dict(self) -> dict[str, Any]:
        """Plain JSON form."""
        return {"id": self.id, "title": self.title, "minutes": self.minutes, "scene": self.scene}

    @classmethod
    def from_dict(cls, data: Any) -> Video:
        """Read the JSON form. Raises RoadmapError."""
        if not isinstance(data, dict):
            raise RoadmapError("a video must be an object")
        return cls(
            id=_text(data.get("id"), "video id", required=True),
            title=_text(data.get("title"), "video title", required=True),
            minutes=_whole(data.get("minutes", 0), "video minutes"),
            scene=_scene(data.get("scene")),
        )


@dataclass(frozen=True)
class VideoFiles:
    """Where a video's parts are on disk."""

    scene: Path
    audio: Path
    timeline: Path
    captions: Path

    def missing(self) -> list[Path]:
        """The parts that aren't there (captions are optional)."""
        return [p for p in (self.scene, self.audio, self.timeline) if not p.is_file()]


def video_files(folder: Path, video: Video) -> VideoFiles:
    """A video's files, for a manifest in ``folder``."""
    scene = folder.joinpath(*PurePosixPath(video.scene).parts)
    stem = scene.with_suffix("")
    return VideoFiles(
        scene=scene,
        audio=stem.with_suffix(".m4a"),
        timeline=stem.with_name(stem.name + ".timeline.json"),
        captions=stem.with_suffix(".vtt"),
    )


def _scene(value: Any) -> str:
    """A scene path: relative, inside the manifest's folder, a .qml file."""
    text = _text(value, "video scene", required=True)
    path = PurePosixPath(text)
    if path.is_absolute() or "\\" in text or ".." in path.parts or path.suffix != ".qml" or ":" in text:
        raise RoadmapError(f"video scene '{text}' must be a .qml file inside the module")
    return text


def videos_field(videos: Sequence[Video]) -> dict[str, Any]:
    """The ``videos`` key of a node's JSON form, left out when it has none."""
    return {"videos": [v.to_dict() for v in videos]} if videos else {}


def read_videos(value: Any, what: str) -> tuple[Video, ...]:
    """A node's videos from its JSON form. Raises RoadmapError."""
    if value is None:
        return ()
    if not isinstance(value, list):
        raise RoadmapError(f"{what} must be a list")
    if len(value) > MAX_VIDEOS:
        raise RoadmapError(f"{what}: at most {MAX_VIDEOS} videos")
    return tuple(Video.from_dict(v) for v in value)


def video_problems(roadmap: Roadmap) -> list[str]:
    """Video ids used twice on a roadmap."""
    ids = [v.id for n in roadmap.nodes() for v in n.videos]
    return [f"video id '{i}' is used twice" for i in sorted({i for i in ids if ids.count(i) > 1})]


@dataclass(frozen=True)
class Caption:
    """One caption: shown from ``start`` to ``end`` seconds."""

    start: float
    end: float
    text: str


def read_captions(path: Path) -> list[Caption]:
    """A WebVTT file's captions, in order; [] when it is missing or can't be read."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []
    out: list[Caption] = []
    i = 0
    while i < len(lines):
        if "-->" in lines[i]:
            start, _, end = lines[i].partition("-->")
            text: list[str] = []
            i += 1
            while i < len(lines) and lines[i].strip():
                text.append(lines[i].strip())
                i += 1
            span = _seconds(start), _seconds(end.split()[0] if end.split() else "")
            if span[0] is not None and span[1] is not None:
                out.append(Caption(span[0], span[1], " ".join(text)))
        i += 1
    return out


def caption_at(captions: Sequence[Caption], t: float) -> str:
    """The caption on screen at ``t`` seconds, or ""."""
    return next((c.text for c in captions if c.start <= t < c.end), "")


def _seconds(stamp: str) -> float | None:
    """``00:01:02.500`` or ``01:02.500`` in seconds."""
    try:
        parts = [float(p) for p in stamp.strip().split(":")]
    except ValueError:
        return None
    if not 1 <= len(parts) <= len(("hours", "minutes", "seconds")):
        return None
    total = 0.0
    for p in parts:
        total = total * 60 + p
    return total
