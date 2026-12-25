"""Cases: the runs of courses that share one workflow and one experiment's files.

A roadmap lists its cases; a course belongs to one case at most. The module chains a workflow's
courses by its case, and the Hub's workflow card shows the case as a strip of stations.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from ._fields import RoadmapError, _ids, _text

if TYPE_CHECKING:
    from .roadmaps import Roadmap


@dataclass(frozen=True)
class Case:
    """Courses that run one after another in a single workflow, on one experiment's files."""

    id: str
    title: str
    nodes: tuple[str, ...]  # course node ids, in the order the workflow takes them
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Plain JSON form."""
        return {
            "id": self.id,
            "title": self.title,
            "nodes": list(self.nodes),
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Case:
        """Read the JSON form. Raises RoadmapError."""
        if not isinstance(data, dict):
            raise RoadmapError("a case must be an object")
        return cls(
            id=_text(data.get("id"), "case id", required=True),
            title=_text(data.get("title"), "case title", required=True),
            nodes=_ids(data.get("nodes", []), "case nodes"),
            description=_text(data.get("description"), "case description"),
        )


def case_problems(cases: Sequence[Case], kinds: Mapping[str, str]) -> list[str]:
    """What is wrong with a roadmap's cases; ``kinds`` maps each node id to its kind."""
    out: list[str] = []
    case_ids = [c.id for c in cases]
    out += [f"case id '{i}' is used twice" for i in sorted({i for i in case_ids if case_ids.count(i) > 1})]
    seen: dict[str, str] = {}
    for case in cases:
        if not case.nodes:
            out.append(f"case '{case.id}' has no courses")
        for node_id in case.nodes:
            if node_id not in kinds:
                out.append(f"case '{case.id}' lists unknown node '{node_id}'")
            elif kinds[node_id] != "course":
                out.append(f"case '{case.id}' lists '{node_id}', which isn't a course")
            if node_id in seen:
                out.append(f"node '{node_id}' is in case '{seen[node_id]}' and case '{case.id}'")
            seen.setdefault(node_id, case.id)
    return out


StationState = Literal["done", "current", "next", "later"]


@dataclass(frozen=True)
class Station:
    """One course of a case, as a workflow's card shows it."""

    node_id: str
    code: str  # the map's short label ("F2"), or the title when the node has none
    title: str
    state: StationState  # done; current (running or paused); next (the one to start); later


def case_stations(
    roadmap: Roadmap, case: Case, completed: Collection[str], current: str | None = None
) -> list[Station]:
    """``case``'s courses in order, each marked done, current (``current``, the course running
    or paused), next (the first not done, when none is current) or later.
    """
    stations: list[Station] = []
    waiting = current is None
    for node_id in case.nodes:
        node = roadmap.node(node_id)
        title = node.title if node else node_id
        code = (node.code if node else "") or title
        if node_id in completed and node_id != current:
            state: StationState = "done"
        elif node_id == current:
            state = "current"
        elif waiting:
            state, waiting = "next", False
        else:
            state = "later"
        stations.append(Station(node_id, code, title, state))
    return stations


def find_case(
    roadmaps: Iterable[Roadmap], case_id: str = "", node_ids: Iterable[str] = ()
) -> tuple[Roadmap, Case] | None:
    """The case named ``case_id``, else the first case holding any of ``node_ids``: a workflow
    saved before cases existed knows only its courses.
    """
    roadmaps = list(roadmaps)
    for roadmap in roadmaps:
        if case_id and (case := roadmap.case(case_id)) is not None:
            return roadmap, case
    for node_id in node_ids:
        for roadmap in roadmaps:
            if (case := roadmap.case_of(node_id)) is not None:
                return roadmap, case
    return None
