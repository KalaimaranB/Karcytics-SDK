"""What moves on the roadmap map: the pulse, the light along the next line, fog, celebrations.

``MapMotion`` holds the moving state and steps it on each timer tick; the map widget owns one,
says which tracks should be fogged, and hands the current values to the painter. Nothing here
draws or touches Qt, so it is tested without a window.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from ...academy.roadmaps import Roadmap, RoadmapStatus

TRAVEL_S = 1.8  # seconds for the light to run along the line to the next station
CELEBRATE_S = 1.6  # how long one celebration burst lasts
CELEBRATE_GAP_S = 0.35  # the delay between one burst and the next
FOG_EASE = 0.3  # how much of the way to its target the fog moves on each tick


def fog_targets(roadmap: Roadmap, status: RoadmapStatus, looking_at: Iterable[str]) -> dict[str, float]:
    """Fog (1) over every locked track and capstone, clear (0) for the stages being looked at."""
    clear = set(looking_at)
    return {
        stage.id: 0.0 if stage.id in clear else 1.0
        for stage in roadmap.stages
        if stage.kind != "trunk" and status.stages.get(stage.id) == "locked"
    }


@dataclass
class MapMotion:
    """The moving parts of the map, stepped by the widget's timer."""

    phase: float = 0.0  # the glow pulse, in radians
    travel: float = 0.0  # 0 … 1 along the line into the next station
    fog: dict[str, float] = field(default_factory=dict)  # stage id -> 1 fogged … 0 clear
    bursts: dict[str, float] = field(default_factory=dict)  # key -> seconds in (< 0: waiting)

    def reset(self, targets: Mapping[str, float]) -> None:
        """A new roadmap: fog set straight to ``targets``, no celebrations."""
        self.fog = dict(targets)
        self.bursts = {}

    def celebrate(self, keys: Iterable[str]) -> None:
        """Queue a burst for each of ``keys``, one after another."""
        self.bursts = {key: -i * CELEBRATE_GAP_S for i, key in enumerate(keys)}

    def fog_level(self, stage_id: str) -> float:
        """How fogged a stage is now: 1 fogged, 0 clear."""
        return self.fog.get(stage_id, 0.0)

    def step(self, dt: float, targets: Mapping[str, float]) -> None:
        """Move everything on by ``dt`` seconds, easing the fog towards ``targets``."""
        self.phase = (self.phase + dt * 2.2) % (2 * math.pi)
        self.travel = (self.travel + dt / TRAVEL_S) % 1.0
        self.fog = {
            stage_id: target
            if abs(target - (level := self.fog.get(stage_id, target))) < 0.02
            else level + (target - level) * FOG_EASE
            for stage_id, target in targets.items()
        }
        self.bursts = {key: elapsed + dt for key, elapsed in self.bursts.items() if elapsed + dt < CELEBRATE_S}

    def fog_now(self) -> dict[str, float]:
        """The tracks with any fog on them, for the painter."""
        return {k: v for k, v in self.fog.items() if v > 0.01}

    def bursts_now(self) -> dict[str, float]:
        """The bursts playing, each as 0 … 1 through its run, for the painter."""
        return {key: t / CELEBRATE_S for key, t in self.bursts.items() if t >= 0}
