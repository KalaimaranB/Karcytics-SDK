"""Roadmap station icons: plain SVG only, compacted from a file, carried by the manifest."""

from __future__ import annotations

from pathlib import Path

import pytest

from karcytics_sdk.academy.icons import MAX_ICON_BYTES, IconError, check_icon, load_icon, with_icons
from karcytics_sdk.academy.roadmaps import Node, Roadmap, RoadmapError, Stage

CIRCLE = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/></svg>'


def test_a_plain_icon_passes_and_empty_means_none() -> None:
    assert check_icon(CIRCLE) == CIRCLE
    assert check_icon("") == ""
    assert check_icon(None) == ""


@pytest.mark.parametrize(
    "bad",
    [
        "<g/>",
        CIRCLE.replace("<circle", "<script>alert(1)</script><circle"),
        CIRCLE.replace("<circle", '<image href="x.png"/><circle'),
        CIRCLE.replace("<circle", '<a href="https://example.com"><circle').replace("/></svg>", "/></a></svg>"),
        CIRCLE.replace("<circle", '<use href="other.svg#x"/><circle'),
        '<!DOCTYPE svg [<!ENTITY x "y">]>' + CIRCLE,
        CIRCLE.replace("</svg>", "<!--" + "x" * MAX_ICON_BYTES + "--></svg>"),
        42,
    ],
)
def test_unsafe_or_wrong_icons_are_refused(bad: object) -> None:
    with pytest.raises(IconError):
        check_icon(bad)


def test_an_internal_reference_is_allowed() -> None:
    icon = CIRCLE.replace("<circle", '<defs><path id="p" d="M0 0"/></defs><use href="#p"/><circle')
    assert check_icon(icon) == icon


def test_load_icon_compacts_the_file(tmp_path: Path) -> None:
    path = tmp_path / "dot.svg"
    path.write_text('<?xml version="1.0"?>\n<!-- a dot -->\n<svg viewBox="0 0 24 24">\n  <circle r="3"/>\n</svg>\n')
    assert load_icon(path) == '<svg viewBox="0 0 24 24"><circle r="3"/></svg>'
    with pytest.raises(IconError):
        load_icon(tmp_path / "missing.svg")


def test_nodes_and_stages_carry_icons_and_short_names() -> None:
    node = Node("a", title="A long title", short="Short", icon=CIRCLE)
    assert Node.from_dict(node.to_dict()) == node
    stage = Stage("s", "Stage", nodes=(node,), icon=CIRCLE)
    assert Stage.from_dict(stage.to_dict()) == stage
    with pytest.raises(RoadmapError):
        Node.from_dict({**node.to_dict(), "icon": "<script/>"})


def test_with_icons_swaps_names_for_markup(tmp_path: Path) -> None:
    (tmp_path / "dot.svg").write_text(CIRCLE)
    roadmap = Roadmap(
        "r",
        "R",
        "m",
        icon="dot",
        stages=(Stage("s", "S", icon="dot", nodes=(Node("a", title="A", icon="dot"), Node("b", title="B"))),),
    )
    out = with_icons(roadmap, tmp_path)
    assert out.stages[0].icon == CIRCLE
    assert out.icon == CIRCLE
    assert Roadmap.from_dict(out.to_dict()) == out
    assert [n.icon for n in out.stages[0].nodes] == [CIRCLE, ""]
    for bad in ("missing", "../dot", "Dot"):
        with pytest.raises(IconError):
            with_icons(Roadmap("r", "R", "m", stages=(Stage("s", "S", icon=bad),)), tmp_path)


def test_stage_art_is_resolved_and_left_out_when_empty(tmp_path: Path) -> None:
    (tmp_path / "dot.svg").write_text(CIRCLE)
    stage = Stage("s", "S", art="dot")
    assert "art" not in Stage("s", "S").to_dict()
    out = with_icons(Roadmap("r", "R", "m", stages=(stage,)), tmp_path)
    assert out.stages[0].art == CIRCLE
    assert Stage.from_dict(out.stages[0].to_dict()) == out.stages[0]
