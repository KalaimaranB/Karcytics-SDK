"""Academy details: sections on a roadmap, stage or node, their JSON form, checks and ``with_details``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from karcytics_sdk.academy.details import MAX_DETAILS, MAX_ITEMS, Detail, with_details
from karcytics_sdk.academy.roadmaps import (
    Node,
    Roadmap,
    RoadmapError,
    Stage,
    manifest_text,
    read_manifest,
    write_manifest,
)


def _roadmap(**node_kwargs) -> Roadmap:
    stage = Stage("trunk", "Fundamentals", kind="trunk", nodes=(Node("f1", "F1", **node_kwargs),))
    return Roadmap("demo.expert", "Expert", "demo", stages=(stage,))


def test_a_section_heads_itself_by_kind_unless_titled():
    assert Detail("theory", "x").heading == "What you'll learn"
    assert Detail("data", "x", title="Files").heading == "Files"


def test_details_survive_the_manifest(tmp_path: Path):
    sections = (
        Detail("question", "Which organ is which?"),
        Detail("theory", items=("Scatter", "Spillover"), title="Theory"),
    )
    roadmap = with_details(_roadmap(), {"demo.expert": sections[:1], "trunk": sections, "f1": sections[1:]})
    path = tmp_path / "roadmaps.json"
    write_manifest(path, "demo", [roadmap])
    [back] = read_manifest(path)
    assert back.details == sections[:1]
    assert back.stages[0].details == sections
    assert back.nodes()[0].details == sections[1:]


def test_a_roadmap_without_details_writes_no_details_key():
    # Manifests written before details existed must stay byte for byte the same.
    assert "details" not in manifest_text("demo", [_roadmap()])


def test_an_unknown_kind_reads_as_a_note():
    # A module on a newer SDK may use a kind this Hub doesn't know; it is shown, not refused.
    node = Node.from_dict({"id": "f1", "details": [{"kind": "lab-safety", "text": "Gloves."}]})
    assert node.details == (Detail("note", "Gloves."),)


@pytest.mark.parametrize(
    "bad",
    [
        {"kind": "goal"},  # neither text nor items
        {"kind": "goal", "items": "one"},
        {"kind": "goal", "items": [""]},
        {"kind": "goal", "text": 3},
        {"kind": "goal", "items": ["x"] * (MAX_ITEMS + 1)},
        {"kind": "goal", "text": "x" * 2001},
        "goal",
    ],
)
def test_a_bad_section_is_refused(bad):
    with pytest.raises(RoadmapError):
        Node.from_dict({"id": "f1", "details": [bad]})


def test_too_many_sections_are_refused_when_read():
    with pytest.raises(RoadmapError, match="sections"):
        Node.from_dict({"id": "f1", "details": [{"text": "x"}] * (MAX_DETAILS + 1)})


def test_an_inline_bad_section_is_a_roadmap_problem():
    # Written in code, a bad section must fail when the manifest is written, not in the Hub.
    roadmap = _roadmap(details=(Detail("goal"),))
    assert any("no text" in p for p in roadmap.problems())
    with pytest.raises(RoadmapError):
        manifest_text("demo", [roadmap])


def test_with_details_refuses_an_unknown_id():
    with pytest.raises(RoadmapError, match="f9"):
        with_details(_roadmap(), {"f9": (Detail("goal", "x"),)})


def test_with_details_adds_after_inline_sections():
    inline = Detail("goal", "first")
    roadmap = with_details(_roadmap(details=(inline,)), {"f1": (Detail("data", "second"),)})
    assert [d.text for d in roadmap.nodes()[0].details] == ["first", "second"]


def test_with_details_refuses_a_bad_or_crowded_section():
    with pytest.raises(RoadmapError):
        with_details(_roadmap(), {"f1": (Detail("goal"),)})
    with pytest.raises(RoadmapError, match="sections"):
        with_details(_roadmap(), {"f1": (Detail("goal", "x"),) * (MAX_DETAILS + 1)})


def test_a_section_leaves_out_its_empty_parts():
    assert json.loads(json.dumps(Detail("goal", "x").to_dict())) == {"kind": "goal", "text": "x"}
