"""Academy roadmaps: a goal made of courses and challenges, in stages a learner can take in parallel.

A **roadmap** ("Flow Cytometry Expert") is a list of **stages**: a trunk everyone takes, **tracks**
that can be taken in any order, and a capstone. A stage holds **nodes**, each a course (guided) or
a challenge (a brief and a dataset, no guidance). A node can need other nodes first, a stage can
need other stages, and a stage is complete when its ``complete_when`` rule is met ("all of A1–A4,
plus any 3 of these challenges").

The module owns its roadmaps: it declares them in code and ships them as a static JSON
**manifest** inside its package (``write_manifest``), pointed to by ``academy_roadmaps`` in its
``[tool.karcytics.plugin]`` table. The Hub reads that manifest and the module's Academy progress
file without starting the module, and draws the map (``read_manifest``, ``read_progress``,
``evaluate``). Nothing here imports Qt or the plugin, so both sides can use it.

A node that is ``planned`` is on the map ("coming soon") but can't be started or completed, so a
stage that holds one can't be completed either.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal, cast

from ._fields import RoadmapError, _choice, _icon, _ids, _text, _whole

FORMAT = 1
MANIFEST_KEY = "academy_roadmaps"  # in [tool.karcytics.plugin]: the manifest's path in the module
MAX_MANIFEST_BYTES = 1_000_000  # a manifest is a few KB; anything this big is not one
MAX_PROGRESS_BYTES = 5_000_000
MAX_NEEDS_DEPTH = 8

NodeKind = Literal["course", "challenge"]
NodeStatus = Literal["ready", "planned"]
StageKind = Literal["trunk", "track", "capstone"]
NodeState = Literal["done", "in_progress", "available", "locked", "planned"]
StageState = Literal["locked", "open", "complete"]

NODE_KINDS: tuple[NodeKind, ...] = ("course", "challenge")
NODE_STATUSES: tuple[NodeStatus, ...] = ("ready", "planned")
STAGE_KINDS: tuple[StageKind, ...] = ("trunk", "track", "capstone")


@dataclass(frozen=True)
class Needs:
    """A completion rule: all of ``items``, or ``count`` of them. An item is an id or another rule.

    ``Needs(("F1", "F2", "F3"))`` is all three; ``Needs(("AX1", "AX2", "AX3"), count=2)`` is any
    two; ``Needs((Needs(("F1", "F2", "F3")), "FX"), count=1)`` is all of F1–F3, or FX alone.
    """

    items: tuple[str | Needs, ...]
    count: int | None = None  # None: all of them

    @property
    def needed(self) -> int:
        """How many items must be met."""
        return len(self.items) if self.count is None else self.count

    def met(self, done: Collection[str]) -> bool:
        """Whether the rule holds when the ids in ``done`` are complete."""
        return self.met_count(done) >= self.needed

    def met_count(self, done: Collection[str]) -> int:
        """How many of the items are met."""
        return sum(1 for item in self.items if (item in done if isinstance(item, str) else item.met(done)))

    def ids(self) -> set[str]:
        """Every id the rule mentions, at any depth."""
        out: set[str] = set()
        for item in self.items:
            out.update({item} if isinstance(item, str) else item.ids())
        return out

    def to_dict(self) -> dict[str, Any]:
        """Plain JSON form."""
        return {
            "count": self.count,
            "items": [item if isinstance(item, str) else item.to_dict() for item in self.items],
        }

    @classmethod
    def from_dict(cls, data: Any, depth: int = 0) -> Needs:
        """Read the JSON form. Raises RoadmapError."""
        if depth > MAX_NEEDS_DEPTH:
            raise RoadmapError("completion rule nested too deeply")
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise RoadmapError("a completion rule needs a list of items")
        items: list[str | Needs] = []
        for item in data["items"]:
            items.append(_text(item, "rule item") if isinstance(item, str) else cls.from_dict(item, depth + 1))
        count = data.get("count")
        if count is not None and (not isinstance(count, int) or isinstance(count, bool)):
            raise RoadmapError("a completion rule's count must be a whole number")
        return cls(tuple(items), count)


@dataclass(frozen=True)
class Node:
    """One course or challenge on a roadmap.

    For a ``ready`` course, the title, description, time and badge can be left empty: ``with_courses``
    fills them from the course itself, so they are written once. A planned node gives its own.
    """

    id: str
    title: str = ""
    description: str = ""
    kind: NodeKind = "course"
    status: NodeStatus = "ready"
    minutes: int = 0
    requires: tuple[str, ...] = ()  # node ids, all of which must be done first
    badge: str = ""
    badge_icon: str = ""
    module: str = ""  # the module that runs it; "" means the roadmap's own module
    code: str = ""  # a short label for the map, e.g. "F1" or "BX2"
    short: str = ""  # the name on the map when it is zoomed out, two or three words
    icon: str = ""  # SVG markup (see karcytics_sdk.academy.icons); the map falls back to ``code``

    def to_dict(self) -> dict[str, Any]:
        """Plain JSON form."""
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "kind": self.kind,
            "status": self.status,
            "minutes": self.minutes,
            "requires": list(self.requires),
            "badge": self.badge,
            "badge_icon": self.badge_icon,
            "module": self.module,
            "code": self.code,
            "short": self.short,
            "icon": self.icon,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Node:
        """Read the JSON form. Raises RoadmapError."""
        if not isinstance(data, dict):
            raise RoadmapError("a node must be an object")
        return cls(
            id=_text(data.get("id"), "node id", required=True),
            title=_text(data.get("title"), "node title"),
            description=_text(data.get("description"), "node description"),
            kind=cast(NodeKind, _choice(data.get("kind", "course"), NODE_KINDS, "node kind")),
            status=cast(NodeStatus, _choice(data.get("status", "ready"), NODE_STATUSES, "node status")),
            minutes=_whole(data.get("minutes", 0), "node minutes"),
            requires=_ids(data.get("requires", []), "node requires"),
            badge=_text(data.get("badge"), "node badge"),
            badge_icon=_text(data.get("badge_icon"), "node badge icon"),
            module=_text(data.get("module"), "node module"),
            code=_text(data.get("code"), "node code"),
            short=_text(data.get("short"), "node short name"),
            icon=_icon(data.get("icon"), "node icon"),
        )


@dataclass(frozen=True)
class Stage:
    """A trunk, track or capstone: nodes, the stages it needs first, and when it is complete."""

    id: str
    title: str
    kind: StageKind = "track"
    description: str = ""
    nodes: tuple[Node, ...] = ()
    requires: tuple[str, ...] = ()  # stage ids, all of which must be complete first
    complete_when: Needs | None = None  # None: every node
    badge: str = ""
    badge_icon: str = ""
    icon: str = ""  # SVG markup for the stage's header
    art: str = ""  # SVG markup drawn faintly behind the stage, like a texture

    @property
    def rule(self) -> Needs:
        """The completion rule, with the default (every node) filled in."""
        return self.complete_when or Needs(tuple(n.id for n in self.nodes))

    def to_dict(self) -> dict[str, Any]:
        """Plain JSON form."""
        return {
            "id": self.id,
            "title": self.title,
            "kind": self.kind,
            "description": self.description,
            "nodes": [n.to_dict() for n in self.nodes],
            "requires": list(self.requires),
            "complete_when": self.complete_when.to_dict() if self.complete_when else None,
            "badge": self.badge,
            "badge_icon": self.badge_icon,
            "icon": self.icon,
            **({"art": self.art} if self.art else {}),
        }

    @classmethod
    def from_dict(cls, data: Any) -> Stage:
        """Read the JSON form. Raises RoadmapError."""
        if not isinstance(data, dict):
            raise RoadmapError("a stage must be an object")
        nodes = data.get("nodes", [])
        if not isinstance(nodes, list):
            raise RoadmapError("a stage's nodes must be a list")
        rule = data.get("complete_when")
        return cls(
            id=_text(data.get("id"), "stage id", required=True),
            title=_text(data.get("title"), "stage title", required=True),
            kind=cast(StageKind, _choice(data.get("kind", "track"), STAGE_KINDS, "stage kind")),
            description=_text(data.get("description"), "stage description"),
            nodes=tuple(Node.from_dict(n) for n in nodes),
            requires=_ids(data.get("requires", []), "stage requires"),
            complete_when=None if rule is None else Needs.from_dict(rule),
            badge=_text(data.get("badge"), "stage badge"),
            badge_icon=_text(data.get("badge_icon"), "stage badge icon"),
            icon=_icon(data.get("icon"), "stage icon"),
            art=_icon(data.get("art"), "stage art"),
        )


@dataclass(frozen=True)
class Roadmap:
    """A goal: stages of courses and challenges, and the badge for finishing it."""

    id: str
    title: str
    module: str  # the module that owns it
    description: str = ""
    stages: tuple[Stage, ...] = ()
    badge: str = ""
    badge_icon: str = ""
    icon: str = ""  # SVG markup for the roadmap's trophy

    def nodes(self) -> list[Node]:
        """Every node, stage by stage."""
        return [n for s in self.stages for n in s.nodes]

    def node(self, node_id: str) -> Node | None:
        """The node with this id, if any."""
        return next((n for n in self.nodes() if n.id == node_id), None)

    def stage(self, stage_id: str) -> Stage | None:
        """The stage with this id, if any."""
        return next((s for s in self.stages if s.id == stage_id), None)

    def stage_of(self, node_id: str) -> Stage | None:
        """The stage holding this node, if any."""
        return next((s for s in self.stages if any(n.id == node_id for n in s.nodes)), None)

    def module_of(self, node: Node) -> str:
        """The module that runs ``node``."""
        return node.module or self.module

    @property
    def minutes(self) -> int:
        """The estimated time of every node, ready or planned."""
        return sum(n.minutes for n in self.nodes())

    def problems(self) -> list[str]:
        """What is wrong with the roadmap's structure; empty when it is sound."""
        out: list[str] = []
        node_ids = [n.id for n in self.nodes()]
        stage_ids = [s.id for s in self.stages]
        out += [f"node id '{i}' is used twice" for i in sorted({i for i in node_ids if node_ids.count(i) > 1})]
        out += [f"stage id '{i}' is used twice" for i in sorted({i for i in stage_ids if stage_ids.count(i) > 1})]
        known_nodes, known_stages = set(node_ids), set(stage_ids)
        for stage in self.stages:
            out += [f"stage '{stage.id}' needs unknown stage '{r}'" for r in stage.requires if r not in known_stages]
            rule_ids = stage.rule.ids()
            out += [f"stage '{stage.id}' completes on unknown node '{i}'" for i in sorted(rule_ids - known_nodes)]
            out += _rule_problems(stage.id, stage.rule)
            for node in stage.nodes:
                out += [f"node '{node.id}' needs unknown node '{r}'" for r in node.requires if r not in known_nodes]
                if not node.title:
                    out.append(f"node '{node.id}' has no title")
        out += _cycles("node", {n.id: n.requires for n in self.nodes()})
        out += _cycles("stage", {s.id: s.requires for s in self.stages})
        return out

    def to_dict(self) -> dict[str, Any]:
        """Plain JSON form."""
        return {
            "id": self.id,
            "title": self.title,
            "module": self.module,
            "description": self.description,
            "stages": [s.to_dict() for s in self.stages],
            "badge": self.badge,
            "badge_icon": self.badge_icon,
            "icon": self.icon,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Roadmap:
        """Read the JSON form. Raises RoadmapError."""
        if not isinstance(data, dict):
            raise RoadmapError("a roadmap must be an object")
        stages = data.get("stages", [])
        if not isinstance(stages, list):
            raise RoadmapError("a roadmap's stages must be a list")
        return cls(
            id=_text(data.get("id"), "roadmap id", required=True),
            title=_text(data.get("title"), "roadmap title", required=True),
            module=_text(data.get("module"), "roadmap module", required=True),
            description=_text(data.get("description"), "roadmap description"),
            stages=tuple(Stage.from_dict(s) for s in stages),
            badge=_text(data.get("badge"), "roadmap badge"),
            badge_icon=_text(data.get("badge_icon"), "roadmap badge icon"),
            icon=_icon(data.get("icon"), "roadmap icon"),
        )


def node_places(roadmaps: Iterable[Roadmap]) -> dict[str, str]:
    """Course or challenge id -> its place on a roadmap, e.g. "Spectral · B2" (stage title, code).

    The first roadmap to list an id wins, so a module's main roadmap should come first.
    """
    places: dict[str, str] = {}
    for roadmap in roadmaps:
        for stage in roadmap.stages:
            for node in stage.nodes:
                places.setdefault(node.id, " · ".join(part for part in (stage.title, node.code) if part))
    return places


def with_courses(roadmap: Roadmap, courses: Iterable[Any]) -> Roadmap:
    """The roadmap with each ready course node's empty fields filled from its ``Course``.

    ``courses`` are ``karcytics_sdk.plugin.tutorial_models.Course`` objects (read by attribute, so
    this module needs no Qt). A course's emoji badge icon is not copied: the map draws icons.
    Raises RoadmapError for a ready course node with no such course.
    """
    by_id = {c.id: c for c in courses}
    stages = []
    for stage in roadmap.stages:
        nodes = []
        for node in stage.nodes:
            course = by_id.get(node.id)
            if node.kind == "course" and node.status == "ready" and (node.module or roadmap.module) == roadmap.module:
                if course is None:
                    raise RoadmapError(f"node '{node.id}' is a ready course, but there is no such course")
                node = replace(
                    node,
                    title=node.title or course.title,
                    description=node.description or course.description,
                    minutes=node.minutes or int(course.estimated_minutes or 0),
                    badge=node.badge or (course.badge_reward or ""),
                )
            nodes.append(node)
        stages.append(replace(stage, nodes=tuple(nodes)))
    return replace(roadmap, stages=tuple(stages))


# ── Manifest ──────────────────────────────────────────────────────────────────


def manifest(module_id: str, roadmaps: Iterable[Roadmap]) -> dict[str, Any]:
    """The manifest's JSON form. Raises RoadmapError if a roadmap isn't sound."""
    out = []
    for roadmap in roadmaps:
        if roadmap.module != module_id:
            raise RoadmapError(f"roadmap '{roadmap.id}' belongs to '{roadmap.module}', not '{module_id}'")
        problems = roadmap.problems()
        if problems:
            raise RoadmapError(f"roadmap '{roadmap.id}': " + "; ".join(problems))
        out.append(roadmap.to_dict())
    return {"format": FORMAT, "module": module_id, "roadmaps": out}


def manifest_text(module_id: str, roadmaps: Iterable[Roadmap]) -> str:
    """The manifest as the text of its file: stable, so a change shows as a small diff."""
    return json.dumps(manifest(module_id, roadmaps), indent=2, ensure_ascii=False) + "\n"


def write_manifest(path: Path, module_id: str, roadmaps: Iterable[Roadmap]) -> None:
    """Write the manifest file a module ships in its package."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(manifest_text(module_id, roadmaps), encoding="utf-8")


def read_manifest(path: Path) -> list[Roadmap]:
    """The roadmaps in a manifest file. Raises RoadmapError when it can't be used."""
    try:
        if path.stat().st_size > MAX_MANIFEST_BYTES:
            raise RoadmapError("the roadmap manifest is too large")
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise RoadmapError(f"can't read the roadmap manifest: {e}") from e
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise RoadmapError("the roadmap manifest has an unknown format")
    module_id = _text(data.get("module"), "manifest module", required=True)
    roadmaps = data.get("roadmaps")
    if not isinstance(roadmaps, list):
        raise RoadmapError("the roadmap manifest has no roadmaps list")
    out = [Roadmap.from_dict(r) for r in roadmaps]
    for roadmap in out:
        if roadmap.module != module_id:
            raise RoadmapError(f"roadmap '{roadmap.id}' claims another module")
        problems = roadmap.problems()
        if problems:
            raise RoadmapError(f"roadmap '{roadmap.id}': " + "; ".join(problems))
    return out


def manifest_path(module_root: Path, plugin_manifest: Mapping[str, Any]) -> Path | None:
    """Where a module's roadmap manifest is, from its plugin manifest, or None if it has none.

    The path must stay inside the module's folder and name a ``.json`` file that exists.
    """
    wanted = plugin_manifest.get(MANIFEST_KEY)
    if not isinstance(wanted, str) or not wanted:
        return None
    root = module_root.resolve()
    path = (root / wanted).resolve()
    if path.suffix != ".json" or not path.is_relative_to(root) or not path.is_file():
        return None
    return path


# ── Progress ──────────────────────────────────────────────────────────────────


def academy_dir(module_id: str) -> Path:
    """The folder a module's Academy keeps its progress in."""
    return Path.home() / ".karcytics" / "plugin_configs" / module_id / "academy"


def progress_path(module_id: str) -> Path:
    """A module's Academy progress file (written by ``AcademyManager``)."""
    return academy_dir(module_id) / "progress.json"


@dataclass(frozen=True)
class Progress:
    """What a learner has done in one module's Academy."""

    completed: frozenset[str] = frozenset()
    fractions: Mapping[str, float] = field(default_factory=dict)  # unfinished attempts, 0–1

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Progress:
        """Read ``AcademyManager``'s progress data. Unknown or malformed parts are skipped."""
        done: set[str] = {c for c in data.get("completed_courses", []) or [] if isinstance(c, str)}
        done |= {b["id"] for b in data.get("badges", []) or [] if isinstance(b, dict) and isinstance(b.get("id"), str)}
        challenges = data.get("challenges", {})
        if isinstance(challenges, dict):
            done |= {k for k, v in challenges.items() if isinstance(v, dict) and v.get("solved") is True}
        fractions: dict[str, float] = {}
        in_progress = data.get("in_progress", {})
        if isinstance(in_progress, dict):
            for course_id, attempt in in_progress.items():
                fraction = _attempt_fraction(attempt)
                if fraction is not None and course_id not in done:
                    fractions[course_id] = fraction
        if isinstance(challenges, dict):
            for challenge_id, entry in challenges.items():
                fraction = _challenge_fraction(entry)
                if fraction is not None and challenge_id not in done:
                    fractions[challenge_id] = fraction
        return cls(frozenset(done), fractions)


def _challenge_fraction(entry: Any) -> float | None:
    """How far an unsolved challenge got: solved tasks over its tasks, or None if none solved."""
    if not isinstance(entry, Mapping):
        return None
    total, tasks = entry.get("total"), entry.get("tasks")
    if not isinstance(total, int) or isinstance(total, bool) or total <= 0 or not isinstance(tasks, Mapping):
        return None
    solved = sum(1 for t in tasks.values() if isinstance(t, Mapping) and t.get("solved") is True)
    return min(solved / total, 0.99) if solved else None


def read_progress(path: Path) -> Progress:
    """A module's Academy progress, or no progress if the file is missing or unreadable."""
    try:
        if path.stat().st_size > MAX_PROGRESS_BYTES:
            return Progress()
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return Progress()
    return Progress.from_dict(data) if isinstance(data, dict) else Progress()


# ── Evaluation ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class RoadmapStatus:
    """Where a learner stands on a roadmap."""

    nodes: Mapping[str, NodeState]
    fractions: Mapping[str, float]  # 0–1 per node: 1 when done, the attempt's share when in progress
    stages: Mapping[str, StageState]
    complete: bool

    @property
    def done_count(self) -> int:
        """How many nodes are done."""
        return sum(1 for s in self.nodes.values() if s == "done")


def evaluate(roadmap: Roadmap, progress: Progress | Mapping[str, Progress]) -> RoadmapStatus:
    """Each node's and stage's state, from the learner's progress.

    ``progress`` is the roadmap's module's progress, or progress by module id for a roadmap whose
    nodes run in several modules. A node done earlier stays done even if its stage is locked now.
    """
    by_module = {roadmap.module: progress} if isinstance(progress, Progress) else dict(progress)

    def _progress(node: Node) -> Progress:
        return by_module.get(roadmap.module_of(node), Progress())

    done = {n.id for n in roadmap.nodes() if n.status == "ready" and n.id in _progress(n).completed}
    complete_stages = {s.id for s in roadmap.stages if s.rule.met(done)}
    stage_states: dict[str, StageState] = {}
    for stage in roadmap.stages:
        if stage.id in complete_stages:
            stage_states[stage.id] = "complete"
        elif all(r in complete_stages for r in stage.requires):
            stage_states[stage.id] = "open"
        else:
            stage_states[stage.id] = "locked"

    node_states: dict[str, NodeState] = {}
    fractions: dict[str, float] = {}
    for stage in roadmap.stages:
        for node in stage.nodes:
            fraction = _progress(node).fractions.get(node.id, 0.0)
            node_states[node.id], fractions[node.id] = _node_state(node, stage_states[stage.id], done, fraction)
    return RoadmapStatus(
        nodes=node_states,
        fractions=fractions,
        stages=stage_states,
        complete=bool(roadmap.stages) and len(complete_stages) == len(roadmap.stages),
    )


def _node_state(node: Node, stage_state: StageState, done: set[str], fraction: float) -> tuple[NodeState, float]:
    """A node's state and fraction done, given its stage's state and what is done."""
    if node.id in done:
        return "done", 1.0
    if node.status == "planned":
        return "planned", 0.0
    if stage_state == "locked" or not all(r in done for r in node.requires):
        return "locked", 0.0
    if fraction > 0:
        return "in_progress", fraction
    return "available", 0.0


# ── Helpers ───────────────────────────────────────────────────────────────────


def _attempt_fraction(attempt: Any) -> float | None:
    if not isinstance(attempt, dict):
        return None
    number, total = attempt.get("step_number"), attempt.get("step_total")
    if not isinstance(number, int | float) or not isinstance(total, int | float) or total <= 0:
        return None
    return max(0.0, min(0.99, float(number) / float(total)))  # never "done" while unfinished


def _rule_problems(stage_id: str, rule: Needs) -> list[str]:
    out = []
    if rule.count is not None and not 0 < rule.count <= len(rule.items):
        out.append(f"stage '{stage_id}' has a rule needing {rule.count} of {len(rule.items)} items")
    for item in rule.items:
        if isinstance(item, Needs):
            out += _rule_problems(stage_id, item)
    return out


def _cycles(what: str, edges: Mapping[str, tuple[str, ...]]) -> list[str]:
    """A problem for each id that can reach itself through ``edges``."""
    out = []
    for start in edges:
        seen: set[str] = set()
        stack = list(edges[start])
        while stack:
            current = stack.pop()
            if current == start:
                out.append(f"{what} '{start}' needs itself")
                break
            if current in seen:
                continue
            seen.add(current)
            stack.extend(edges.get(current, ()))
    return out
