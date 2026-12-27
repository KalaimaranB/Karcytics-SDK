"""A roadmap as a map shows it: the roadmap, the modules it uses, and where the learner stands.

The Hub builds one per installed module's roadmap (it finds the manifests and reads progress from
disk); a module builds its own for its Academy window. The map and its side panel
(``karcytics_sdk.plugin.roadmap``) draw from it. Milestones are what the map celebrates: a done
station, an earned badge, the trophy. Nothing here imports Qt.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .roadmaps import Roadmap, RoadmapStatus
from .videos import Video, VideoFiles, video_files

TROPHY_MILESTONE = "trophy"
BADGE_PREFIX = "badge:"


@dataclass(frozen=True)
class InstalledRoadmap:
    """A roadmap, the display names of the modules it uses, and the learner's status on it."""

    roadmap: Roadmap
    module_names: Mapping[str, str]  # module id -> display name, for every module it uses
    status: RoadmapStatus
    folder: Path | None = None  # the manifest's folder, where its videos are; None: no videos play

    @property
    def module_name(self) -> str:
        """The display name of the module that owns the roadmap."""
        return self.module_names.get(self.roadmap.module, self.roadmap.module)

    def name_of(self, module_id: str) -> str:
        """The display name of a module, or its id if it isn't installed."""
        return self.module_names.get(module_id, module_id)

    def installed(self, module_id: str) -> bool:
        """Whether that module is installed."""
        return module_id in self.module_names

    def video_files(self, video: Video) -> VideoFiles | None:
        """Where a video's files are, or None when the roadmap's folder isn't known."""
        return video_files(self.folder, video) if self.folder is not None else None


def milestones(entry: InstalledRoadmap) -> list[str]:
    """What the learner has reached on a roadmap: done nodes, then earned badges, then the trophy.

    A badge is ``badge:<stage id>``, earned when its stage is complete.
    """
    status, roadmap = entry.status, entry.roadmap
    reached = [n.id for n in roadmap.nodes() if status.nodes.get(n.id) == "done"]
    reached += [f"{BADGE_PREFIX}{s.id}" for s in roadmap.stages if status.stages.get(s.id) == "complete"]
    return reached + ([TROPHY_MILESTONE] if status.complete else [])


class MilestoneStore(Protocol):
    """Remembers which milestones the learner was already shown, so each is celebrated once.

    The Hub keeps one in its data folder. A map given none celebrates nothing.
    """

    def news(self, entry: InstalledRoadmap) -> list[str]:
        """What was reached since the roadmap was last seen, in order."""
        ...

    def mark_seen(self, entry: InstalledRoadmap) -> None:
        """Remember everything reached on the roadmap now."""
        ...


class WatchedVideos(Protocol):
    """Remembers which roadmap videos the learner has watched to the end.

    The Hub keeps one in its data folder; a module keeps its own. A map given none shows every
    video as not yet watched.
    """

    def watched(self, video_id: str) -> bool:
        """Whether the video was watched."""
        ...

    def mark_watched(self, video_id: str) -> None:
        """Remember the video as watched."""
        ...
