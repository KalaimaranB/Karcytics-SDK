"""The Roadmaps side panel draws a roadmap's, stage's and station's details."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QWidget

from karcytics_sdk.academy.details import Detail, with_details
from karcytics_sdk.academy.installed import InstalledRoadmap
from karcytics_sdk.academy.roadmaps import Node, Progress, Roadmap, Stage, evaluate
from karcytics_sdk.plugin.roadmap.detail import RoadmapDetail

QUESTION = Detail("question", "Which organ did each mystery sample come from?")


def _entry() -> InstalledRoadmap:
    trunk = Stage("trunk", "Fundamentals", kind="trunk", nodes=(Node("f1", "Basics", code="F1"),))
    roadmap = Roadmap("demo.expert", "Expert", "demo", stages=(trunk,))
    roadmap = with_details(
        roadmap,
        {
            "demo.expert": (Detail("story", "Your first term at the Core."),),
            "trunk": (QUESTION,),
            "f1": (
                Detail("goal", "Read the data as measurements."),
                Detail("theory", items=("Scatter", "<b>Spillover</b>")),
                Detail("data", "Ten tubes.", title="The MICB 323 set"),
            ),
        },
    )
    return InstalledRoadmap(roadmap, {"demo": "Demo"}, evaluate(roadmap, Progress()))


def _texts(panel: QWidget) -> list[str]:
    return [label.text() for label in panel.findChildren(QLabel)]


def test_a_station_shows_its_sections_in_order(qtbot) -> None:
    panel = RoadmapDetail()
    qtbot.addWidget(panel)
    panel.show_roadmap(_entry())
    panel.show_node("f1")
    texts = _texts(panel)
    order = ["GOAL", "Read the data as measurements.", "WHAT YOU'LL LEARN", "Scatter"]
    order += ["THE MICB 323 SET", "Ten tubes."]
    assert [t for t in texts if t in order] == order


def test_section_text_is_plain_never_rich(qtbot) -> None:
    panel = RoadmapDetail()
    qtbot.addWidget(panel)
    panel.show_roadmap(_entry())
    panel.show_node("f1")
    [label] = [lb for lb in panel.findChildren(QLabel) if lb.text() == "<b>Spillover</b>"]
    assert label.textFormat() == Qt.TextFormat.PlainText


def test_a_stage_question_is_a_callout(qtbot) -> None:
    panel = RoadmapDetail()
    qtbot.addWidget(panel)
    panel.show_roadmap(_entry())
    panel.show_stage("trunk")
    [callout] = panel.findChildren(QFrame, "academy_detail_callout")
    words = [label.text() for label in callout.findChildren(QLabel)]
    assert words == ["THE QUESTION", QUESTION.text]


def test_the_overview_shows_the_roadmaps_own_details(qtbot) -> None:
    panel = RoadmapDetail()
    qtbot.addWidget(panel)
    panel.show_roadmap(_entry())
    assert "Your first term at the Core." in _texts(panel)


def test_no_details_draw_nothing_extra(qtbot) -> None:
    trunk = Stage("trunk", "Fundamentals", kind="trunk", nodes=(Node("f1", "Basics"),))
    roadmap = Roadmap("demo.expert", "Expert", "demo", stages=(trunk,))
    panel = RoadmapDetail()
    qtbot.addWidget(panel)
    panel.show_roadmap(InstalledRoadmap(roadmap, {"demo": "Demo"}, evaluate(roadmap, Progress())))
    panel.show_node("f1")
    assert not panel.findChildren(QWidget, "academy_detail_section")
    assert not panel.findChildren(QFrame, "academy_detail_callout")
