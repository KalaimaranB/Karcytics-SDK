"""Academy roadmaps: structure checks, the manifest round trip, progress and node states."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from karcytics_sdk.academy.roadmaps import (
    MANIFEST_KEY,
    Case,
    Needs,
    Node,
    Progress,
    Roadmap,
    RoadmapError,
    Stage,
    case_stations,
    evaluate,
    find_case,
    manifest_path,
    manifest_text,
    read_manifest,
    read_progress,
    with_courses,
    write_manifest,
)


@dataclass
class _Course:
    id: str
    title: str
    description: str = ""
    estimated_minutes: int = 0
    badge_reward: str | None = None
    badge_icon: str = ""


def _roadmap() -> Roadmap:
    trunk = Stage(
        "trunk",
        "Fundamentals",
        kind="trunk",
        nodes=(
            Node("f1", "F1", code="F1"),
            Node("f2", "F2", requires=("f1",)),
            Node("fx", "Checkpoint", kind="challenge"),
        ),
        complete_when=Needs((Needs(("f1", "f2")), "fx"), count=1),
    )
    track = Stage(
        "track",
        "Track",
        nodes=(
            Node("a1", "A1"),
            Node("a2", "A2", requires=("a1",)),
            Node("ax1", "Challenge 1", kind="challenge"),
            Node("ax2", "Challenge 2", kind="challenge"),
        ),
        requires=("trunk",),
        complete_when=Needs(("a1", "a2", Needs(("ax1", "ax2"), count=1))),
    )
    soon = Stage("soon", "Coming", nodes=(Node("b1", "B1", status="planned"),), requires=("trunk",))
    capstone = Stage(
        "cap", "Capstone", kind="capstone", nodes=(Node("c", "Case", kind="challenge"),), requires=("track", "soon")
    )
    return Roadmap("demo.expert", "Expert", "demo", stages=(trunk, track, soon, capstone))


def test_needs_all_any_and_nested() -> None:
    rule = Needs((Needs(("a", "b")), "x"), count=1)
    assert not rule.met(set())
    assert not rule.met({"a"})
    assert rule.met({"a", "b"})
    assert rule.met({"x"})
    assert rule.ids() == {"a", "b", "x"}
    assert Needs.from_dict(rule.to_dict()) == rule


def test_a_sound_roadmap_has_no_problems() -> None:
    assert _roadmap().problems() == []


def test_problems_name_what_is_wrong() -> None:
    bad = Roadmap(
        "r",
        "R",
        "demo",
        stages=(
            Stage(
                "s",
                "S",
                nodes=(
                    Node("a", "A", requires=("b",)),
                    Node("b", "B", requires=("a",)),
                    Node("a", "Again", requires=("b",)),
                    Node("c", requires=("ghost",)),
                ),
                requires=("nowhere",),
                complete_when=Needs(("a", "missing"), count=3),
            ),
        ),
    )
    problems = " | ".join(bad.problems())
    for expected in (
        "'a' is used twice",
        "unknown stage 'nowhere'",
        "unknown node 'missing'",
        "needing 3 of 2",
        "unknown node 'ghost'",
        "'c' has no title",
        "node 'a' needs itself",
    ):
        assert expected in problems


def test_manifest_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "academy" / "roadmaps.json"
    write_manifest(path, "demo", [_roadmap()])
    assert read_manifest(path) == [_roadmap()]
    assert manifest_text("demo", [_roadmap()]) == path.read_text(encoding="utf-8")


def test_manifest_refuses_another_modules_roadmap_and_bad_structure(tmp_path: Path) -> None:
    with pytest.raises(RoadmapError, match="belongs to"):
        manifest_text("other", [_roadmap()])
    path = tmp_path / "roadmaps.json"
    data = json.loads(manifest_text("demo", [_roadmap()]))
    data["roadmaps"][0]["stages"][0]["nodes"][1]["requires"] = ["nobody"]
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RoadmapError, match="unknown node 'nobody'"):
        read_manifest(path)


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        json.dumps({"format": 99, "module": "demo", "roadmaps": []}),
        json.dumps([1, 2]),
        json.dumps({"format": 1, "module": "demo", "roadmaps": [{"id": "r", "title": 5, "module": "demo"}]}),
    ],
)
def test_unusable_manifests_raise(tmp_path: Path, content: str) -> None:
    path = tmp_path / "roadmaps.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(RoadmapError):
        read_manifest(path)


def test_manifest_path_stays_inside_the_module(tmp_path: Path) -> None:
    (tmp_path / "mod" / "academy").mkdir(parents=True)
    (tmp_path / "mod" / "academy" / "roadmaps.json").write_text("{}", encoding="utf-8")
    (tmp_path / "outside.json").write_text("{}", encoding="utf-8")
    root = tmp_path / "mod"
    assert manifest_path(root, {MANIFEST_KEY: "academy/roadmaps.json"}) == (root / "academy/roadmaps.json").resolve()
    assert manifest_path(root, {MANIFEST_KEY: "../outside.json"}) is None
    assert manifest_path(root, {MANIFEST_KEY: "academy/missing.json"}) is None
    assert manifest_path(root, {}) is None


def test_with_courses_fills_ready_courses_only() -> None:
    roadmap = Roadmap(
        "r",
        "R",
        "demo",
        stages=(
            Stage(
                "s",
                "S",
                nodes=(Node("c1"), Node("p", "Planned", status="planned"), Node("x", "Challenge", kind="challenge")),
            ),
        ),
    )
    filled = with_courses(roadmap, [_Course("c1", "Course one", "About it", 40, "Badge", "🔬")])
    node = filled.node("c1")
    assert node is not None
    assert (node.title, node.description, node.minutes, node.badge, node.badge_icon) == (
        "Course one",
        "About it",
        40,
        "Badge",
        "",
    )
    assert filled.node("p") == roadmap.node("p")
    with pytest.raises(RoadmapError, match="no such course"):
        with_courses(roadmap, [])


def test_progress_reads_the_academy_managers_file(tmp_path: Path) -> None:
    path = tmp_path / "progress.json"
    path.write_text(
        json.dumps(
            {
                "completed_courses": ["f1"],
                "badges": [{"id": "f2", "label": "B"}, "junk"],
                "challenges": {"fx": {"solved": True}, "ax1": {"solved": False}},
                "in_progress": {
                    "a1": {"step_number": 5, "step_total": 10},
                    "f1": {"step_number": 1, "step_total": 2},
                    "bad": {"step_total": 0},
                },
            }
        ),
        encoding="utf-8",
    )
    progress = read_progress(path)
    assert progress.completed == {"f1", "f2", "fx"}
    assert progress.fractions == {"a1": 0.5}
    assert read_progress(tmp_path / "missing.json") == Progress()
    (tmp_path / "broken.json").write_text("{", encoding="utf-8")
    assert read_progress(tmp_path / "broken.json") == Progress()


def test_evaluate_with_no_progress() -> None:
    status = evaluate(_roadmap(), Progress())
    assert status.stages == {"trunk": "open", "track": "locked", "soon": "locked", "cap": "locked"}
    assert status.nodes["f1"] == "available"
    assert status.nodes["f2"] == "locked"  # needs f1
    assert status.nodes["fx"] == "available"  # the test-out is open from the start
    assert status.nodes["a1"] == "locked"
    assert status.nodes["b1"] == "planned"
    assert not status.complete


def test_evaluate_test_out_opens_the_tracks() -> None:
    status = evaluate(_roadmap(), Progress(frozenset({"fx"}), {"a1": 0.25}))
    assert status.stages["trunk"] == "complete"
    assert status.stages["track"] == "open"
    assert status.nodes["a1"] == "in_progress"
    assert status.fractions["a1"] == 0.25
    assert status.nodes["f1"] == "available"  # still worth taking


def test_planned_nodes_keep_their_stage_and_the_capstone_closed() -> None:
    done = frozenset({"f1", "f2", "a1", "a2", "ax2"})
    status = evaluate(_roadmap(), Progress(done))
    assert status.stages["track"] == "complete"
    assert status.stages["soon"] == "open"
    assert status.stages["cap"] == "locked"
    assert status.done_count == 5


def test_done_stays_done_and_other_modules_count_by_module() -> None:
    roadmap = Roadmap(
        "r",
        "R",
        "demo",
        stages=(Stage("s", "S", nodes=(Node("mine", "Mine"), Node("theirs", "Theirs", module="other"))),),
    )
    status = evaluate(roadmap, {"demo": Progress(frozenset({"mine"})), "other": Progress(frozenset({"theirs"}))})
    assert status.complete
    status = evaluate(roadmap, Progress(frozenset({"mine", "theirs"})))
    assert status.nodes["theirs"] == "available"  # only the other module's own progress counts


# ── Cases: courses that share one workflow ───────────────────────────────────


def _with_cases(*cases: Case) -> Roadmap:
    from dataclasses import replace

    return replace(_roadmap(), cases=cases)


def test_a_case_names_its_courses_in_order_and_round_trips(tmp_path: Path) -> None:
    roadmap = _with_cases(Case("organs", "Mystery Organs", ("f1", "f2", "a1")), Case("solo", "Solo", ("a2",)))
    assert roadmap.problems() == []
    assert roadmap.case_of("f2") == roadmap.case("organs")
    assert roadmap.case_of("fx") is None
    path = tmp_path / "roadmaps.json"
    write_manifest(path, roadmap.module, [roadmap])
    assert read_manifest(path)[0].cases == roadmap.cases


def test_a_roadmap_without_cases_writes_no_cases_key() -> None:
    assert "cases" not in _roadmap().to_dict()


def test_case_problems_are_named() -> None:
    problems = _with_cases(
        Case("one", "One", ("f1", "nope", "fx")),
        Case("two", "Two", ("f1",)),
        Case("two", "Again", ()),
    ).problems()
    assert "case 'one' lists unknown node 'nope'" in problems
    assert "case 'one' lists 'fx', which isn't a course" in problems
    assert "node 'f1' is in case 'one' and case 'two'" in problems
    assert "case id 'two' is used twice" in problems
    assert "case 'two' has no courses" in problems


def test_stations_mark_done_current_next_and_later() -> None:
    roadmap = _with_cases(Case("organs", "Mystery Organs", ("f1", "f2", "a1", "a2")))
    case = roadmap.case("organs")
    assert case is not None
    states = lambda done, now=None: [s.state for s in case_stations(roadmap, case, done, now)]  # noqa: E731
    assert states([]) == ["next", "later", "later", "later"]
    assert states(["f1"]) == ["done", "next", "later", "later"]
    assert states(["f1"], "f2") == ["done", "current", "later", "later"]
    assert states(["f1", "f2", "a1", "a2"]) == ["done"] * 4
    assert [s.code for s in case_stations(roadmap, case, [])] == ["F1", "F2", "A1", "A2"]  # title without a code


def test_find_case_by_id_or_by_a_course_it_holds() -> None:
    roadmap = _with_cases(Case("organs", "Mystery Organs", ("f1", "f2")))
    assert find_case([roadmap], "organs") == (roadmap, roadmap.cases[0])
    assert find_case([roadmap], "", ["zz", "f2"]) == (roadmap, roadmap.cases[0])
    assert find_case([roadmap], "gone", ["zz"]) is None
