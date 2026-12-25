"""The side panel's view of one stage of a roadmap: what the trunk, a track or the capstone is about.

Shown when the learner clicks a track's own space on the map (not a station). It says what the
stage teaches, what opens it, what completes it (the module's rule, in words, with what is already
met ticked), what it earns, and lists its stations; picking one shows that station instead.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QSizePolicy, QWidget

from ...academy.installed import InstalledRoadmap
from ...academy.roadmaps import Needs, Roadmap, RoadmapStatus, Stage
from ..plugin_theme import Colors, Fonts, theme_manager
from .details import add_details
from .glyphs import CHECK, COURSE, MEDAL, OPEN, qicon
from .style import stage_colour
from .widgets import STAGE_TEXT, STATE_TEXT, hours, plain_label

if TYPE_CHECKING:
    from .detail import RoadmapDetail

STAGE_KIND_TEXT = {"trunk": "FUNDAMENTALS", "track": "TRACK", "capstone": "CAPSTONE"}


def rule_lines(roadmap: Roadmap, status: RoadmapStatus, rule: Needs) -> list[tuple[bool, str]]:
    """A completion rule in words, one line per part, each with whether it is met."""
    done = {node_id for node_id, state in status.nodes.items() if state == "done"}

    def name(node_id: str) -> str:
        node = roadmap.node(node_id)
        if node is None:
            return node_id
        return f"{node.code}  {node.short or node.title}" if node.code else node.title

    def code(item: str | Needs) -> str:
        if isinstance(item, Needs):
            return "(" + ", ".join(code(i) for i in item.items) + ")"
        node = roadmap.node(item)
        return (node.code or node.title) if node is not None else item

    def group(needs: Needs) -> str:
        if needs.count is None or needs.count >= len(needs.items):
            label = "All of"
        else:
            label = "One of" if needs.count == 1 else f"Any {needs.count} of"
        return f"{label} {', '.join(code(i) for i in needs.items)}"

    if rule.count is not None and rule.count < len(rule.items):
        return [(rule.met(done), group(rule))]
    return [
        (item in done, name(item)) if isinstance(item, str) else (item.met(done), group(item)) for item in rule.items
    ]


def build_stage(panel: RoadmapDetail, entry: InstalledRoadmap, stage: Stage) -> None:
    """Fill ``panel`` with ``stage``."""
    roadmap, status = entry.roadmap, entry.status
    colour = stage_colour(roadmap, stage.id).name()
    state = status.stages.get(stage.id, "locked")
    state_colour = {"complete": Colors.ACCENT_SUCCESS, "open": colour}.get(state, Colors.FG_SECONDARY)
    panel.add_row(
        panel.chip(STAGE_KIND_TEXT[stage.kind], colour, filled=True),
        panel.chip(STAGE_TEXT[state], state_colour),
    )
    panel.add_icon_text(
        stage.icon or OPEN, stage.title, colour=Colors.FG_PRIMARY, font=Fonts.H2,
        icon_colour=colour, size=26,
    )  # fmt: skip
    if stage.description:
        panel.add_text(stage.description, colour=Colors.FG_PRIMARY)
    nodes = stage.nodes
    done = sum(1 for n in nodes if status.nodes.get(n.id) == "done")
    ready = sum(1 for n in nodes if n.status == "ready")
    minutes = sum(n.minutes for n in nodes)
    facts = [f"{done} of {len(nodes)} done", f"{ready} ready"]
    if ready < len(nodes):
        facts.append(f"{len(nodes) - ready} coming soon")
    if minutes:
        facts.append(hours(minutes))
    panel.add_text("  ·  ".join(facts), colour=Colors.FG_SECONDARY, font=Fonts.CAPTION)
    if stage.badge:
        earned = state == "complete"
        panel.add_icon_text(
            MEDAL,
            f"{'Earned' if earned else 'Earns'} {stage.badge}",
            colour=Colors.ACCENT_WARNING if earned else colour,
            font=Fonts.CAPTION,
        )
    add_details(panel, stage.details, colour)
    _needs_sections(panel, roadmap, status, stage)
    _stations(panel, entry, stage)


def _needs_sections(panel: RoadmapDetail, roadmap: Roadmap, status: RoadmapStatus, stage: Stage) -> None:
    opens = [s for s in (roadmap.stage(r) for r in stage.requires) if s is not None]
    if opens:
        panel.add_divider()
        panel.add_text("OPENS AFTER", colour=Colors.FG_SECONDARY, font=Fonts.CAPTION)
        for other in opens:
            met = status.stages.get(other.id) == "complete"
            _tick(panel, met, f"{other.title} complete")
    panel.add_divider()
    panel.add_text("TO COMPLETE IT", colour=Colors.FG_SECONDARY, font=Fonts.CAPTION)
    for met, text in rule_lines(roadmap, status, stage.rule):
        _tick(panel, met, text)


def _tick(panel: RoadmapDetail, met: bool, text: str) -> None:
    mark, tone = (CHECK, Colors.ACCENT_SUCCESS) if met else (OPEN, Colors.FG_SECONDARY)
    panel.add_icon_text(mark, text, colour=tone, font=Fonts.CAPTION, size=12)


def _stations(panel: RoadmapDetail, entry: InstalledRoadmap, stage: Stage) -> None:
    panel.add_divider()
    panel.add_text("STATIONS", colour=Colors.FG_SECONDARY, font=Fonts.CAPTION)
    colour = stage_colour(entry.roadmap, stage.id).name()
    for node in stage.nodes:
        state = entry.status.nodes.get(node.id, "locked")
        tone = {
            "done": Colors.ACCENT_SUCCESS,
            "available": colour,
            "in_progress": colour,
        }.get(state, Colors.FG_SECONDARY)
        label = f"{node.code}  {node.short or node.title}" if node.code else node.title
        button = QPushButton(label.replace("&", "&&"))  # "&" would mark a shortcut
        button.setObjectName("academy_stage_station")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFont(Fonts.CAPTION)
        button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        icon, size = qicon(node.icon or COURSE, 14, tone)
        button.setIcon(icon)
        button.setIconSize(size)
        button.setToolTip(node.title)
        theme_manager.apply_style(
            button,
            f"""
            QPushButton {{
                text-align: left; color: {tone}; background: transparent;
                border: none; border-radius: 6px; padding: 4px 6px;
            }}
            QPushButton:hover {{ background: {Colors.BG_MEDIUM}; }}
            """,
        )
        button.clicked.connect(lambda *_, n=node.id: panel.node_requested.emit(n))
        note = plain_label(STATE_TEXT[state].lower(), wrap=False)
        note.setFont(Fonts.CAPTION)
        theme_manager.apply_style(note, f"color: {Colors.FG_SECONDARY}; background: transparent; border: none;")
        row = QWidget()
        theme_manager.apply_style(row, "background: transparent; border: none;")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(button, 1)
        layout.addWidget(note)
        panel.add_widget(row)
