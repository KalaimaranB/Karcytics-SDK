"""Details: the longer story of a roadmap, a stage, a course or a challenge, in titled sections.

A node's ``description`` is its one-paragraph pitch. ``details`` say the rest: the question it
investigates, its goal, the theory, what it teaches in the software, the data it uses and where it
fits the story. Each section is plain text: a paragraph, a list of points, or both.

A host draws the sections in the order given and styles each kind its own way (a ``question``
stands out). A kind the host doesn't know is drawn as a ``note``, so a module can use a kind a
newer SDK adds without breaking an older Hub.

The module owns the words. It can write them inline (``Node(..., details=(...))``), or keep them
apart from the roadmap's shape, by id, and add them with ``with_details``:

    DETAILS = {
        "flow_trunk": (Detail("question", "Which organ did each mystery sample come from?"),),
        "flow_course_1_fundamentals": (
            Detail("goal", "Read the data as measurements."),
            Detail("theory", items=("Scatter: size and complexity", "Spillover")),
        ),
    }
    ROADMAP = with_details(ROADMAP, DETAILS)
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Literal, cast

from ._fields import RoadmapError, _text

if TYPE_CHECKING:
    from .roadmaps import Roadmap

DetailKind = Literal["question", "goal", "story", "theory", "skills", "data", "note"]
DETAIL_KINDS: tuple[DetailKind, ...] = ("question", "goal", "story", "theory", "skills", "data", "note")

# The heading a section gets when it has no title of its own.
HEADINGS: Mapping[str, str] = {
    "question": "The question",
    "goal": "Goal",
    "story": "Where it fits",
    "theory": "What you'll learn",
    "skills": "In the software",
    "data": "The data",
    "note": "Note",
}

MAX_DETAILS = 16  # sections on one node, stage or roadmap
MAX_ITEMS = 24  # points in one section
MAX_CHARS = 2_000  # one paragraph or one point


@dataclass(frozen=True)
class Detail:
    """One section: a kind, an optional title, and a paragraph and/or a list of points."""

    kind: DetailKind = "note"
    text: str = ""
    items: tuple[str, ...] = ()
    title: str = ""  # "" means the kind's own heading

    @property
    def heading(self) -> str:
        """What the section is headed: its title, or its kind's heading."""
        return self.title or HEADINGS[self.kind]

    def to_dict(self) -> dict[str, Any]:
        """Plain JSON form; empty parts are left out."""
        out: dict[str, Any] = {"kind": self.kind}
        if self.title:
            out["title"] = self.title
        if self.text:
            out["text"] = self.text
        if self.items:
            out["items"] = list(self.items)
        return out

    @classmethod
    def from_dict(cls, data: Any) -> Detail:
        """Read the JSON form. An unknown kind becomes a note. Raises RoadmapError."""
        if not isinstance(data, dict):
            raise RoadmapError("a detail must be an object")
        kind = data.get("kind", "note")
        items = data.get("items", [])
        if not isinstance(items, list) or not all(isinstance(i, str) and i for i in items):
            raise RoadmapError("a detail's items must be a list of text")
        detail = cls(
            kind=cast(DetailKind, kind if kind in DETAIL_KINDS else "note"),
            text=_text(data.get("text"), "detail text"),
            items=tuple(items),
            title=_text(data.get("title"), "detail title"),
        )
        detail.check()
        return detail

    def check(self) -> None:
        """Raise RoadmapError if the section is empty or too long."""
        if not self.text and not self.items:
            raise RoadmapError(f"the '{self.heading}' detail has no text and no items")
        if len(self.items) > MAX_ITEMS:
            raise RoadmapError(f"the '{self.heading}' detail has more than {MAX_ITEMS} items")
        if any(len(part) > MAX_CHARS for part in (self.text, self.title, *self.items)):
            raise RoadmapError(f"the '{self.heading}' detail has text longer than {MAX_CHARS} characters")


def details_to_list(details: Sequence[Detail]) -> list[dict[str, Any]]:
    """The JSON form of a run of sections."""
    return [d.to_dict() for d in details]


def details_field(details: Sequence[Detail]) -> dict[str, Any]:
    """``{"details": [...]}`` for a ``to_dict``, or nothing when there are none, so manifests
    written before details existed stay byte for byte the same.
    """
    return {"details": details_to_list(details)} if details else {}


def detail_problems(owner_id: str, details: Sequence[Detail]) -> list[str]:
    """What is wrong with one node's, stage's or roadmap's sections; empty when they are sound."""
    out = [f"'{owner_id}' has more than {MAX_DETAILS} detail sections"] if len(details) > MAX_DETAILS else []
    for section in details:
        try:
            section.check()
        except RoadmapError as exc:
            out.append(f"'{owner_id}': {exc}")
    return out


def read_details(value: Any, what: str) -> tuple[Detail, ...]:
    """Read a run of sections from JSON (missing means none). Raises RoadmapError."""
    if value is None:
        return ()
    if not isinstance(value, list):
        raise RoadmapError(f"{what} must be a list")
    if len(value) > MAX_DETAILS:
        raise RoadmapError(f"{what} has more than {MAX_DETAILS} sections")
    return tuple(Detail.from_dict(d) for d in value)


def with_details(roadmap: Roadmap, details: Mapping[str, Sequence[Detail]]) -> Roadmap:
    """The roadmap with sections added by id: the roadmap's own id, a stage's or a node's.

    They come after any the roadmap already declares inline. Raises RoadmapError for an id the
    roadmap doesn't have (a typo would otherwise drop the words silently) or a section that isn't
    sound.
    """
    known = {roadmap.id} | {s.id for s in roadmap.stages} | {n.id for n in roadmap.nodes()}
    unknown = sorted(set(details) - known)
    if unknown:
        raise RoadmapError(f"details for unknown ids: {', '.join(unknown)}")

    def added(item_id: str, current: tuple[Detail, ...]) -> tuple[Detail, ...]:
        out = current + tuple(details.get(item_id, ()))
        problems = detail_problems(item_id, out)
        if problems:
            raise RoadmapError("; ".join(problems))
        return out

    stages = tuple(
        replace(
            stage,
            details=added(stage.id, stage.details),
            nodes=tuple(replace(n, details=added(n.id, n.details)) for n in stage.nodes),
        )
        for stage in roadmap.stages
    )
    return replace(roadmap, stages=stages, details=added(roadmap.id, roadmap.details))
