"""The Academy catalog's Map view: the module's own roadmaps, drawn as the Hub draws them.

``AcademyCatalogWindow`` shows a module's courses as a list; given the module's roadmaps it also
offers this map (``karcytics_sdk.plugin.roadmap``), so a learner sees what needs what without
leaving the module. A station's button starts, continues or opens its course or challenge right
here. Nothing is celebrated on this map: the Hub's Roadmaps page holds the badge ceremony, and a
badge celebrated in two places would be celebrated twice.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QPushButton, QStackedWidget, QWidget

from ..academy.installed import InstalledRoadmap
from ..academy.roadmaps import Progress, Roadmap, evaluate, progress_path, read_progress
from .plugin_theme import Colors, theme_manager
from .roadmap.view import RoadmapsView


def module_name(module_id: str) -> str:
    """A module's name for people, from its id ("flow_cytometry" is "Flow Cytometry")."""
    return module_id.replace("_", " ").title()


def module_roadmaps(
    roadmaps: Iterable[Roadmap],
    module_id: str,
    read: Callable[[str], Progress] | None = None,
) -> list[InstalledRoadmap]:
    """The module's roadmaps with where the learner stands on each.

    Progress comes from each module's Academy progress file, the one the Hub reads too
    (``read`` replaces that, for tests). Only this module counts as installed here: a station
    another module runs shows as such in the side panel.
    """
    reader = read or (lambda m: read_progress(progress_path(m)))
    out = []
    for roadmap in roadmaps:
        used = {roadmap.module_of(n) for n in roadmap.nodes()} | {roadmap.module}
        status = evaluate(roadmap, {m: reader(m) for m in used})
        out.append(InstalledRoadmap(roadmap, {module_id: module_name(module_id)}, status))
    return out


def map_page(
    roadmaps: list[InstalledRoadmap],
    module_id: str,
    on_station: Callable[[str, str], None],
    parent: QWidget | None = None,
) -> RoadmapsView:
    """The map, its side panel and the zoom tools; a station's button calls ``on_station(kind, id)``.

    Stations another module runs are left to the Hub: their button does nothing here.
    """
    view = RoadmapsView(roadmaps, parent, host_module=module_id)

    def _requested(station_module: str, kind: str, node_id: str) -> None:
        if station_module == module_id:
            on_station(kind, node_id)

    view.station_requested.connect(_requested)
    return view


class ViewSwitch(QWidget):
    """Two joined buttons, List and Map, choosing how the catalog shows the courses."""

    LIST, MAP = 0, 1
    changed = Signal(int)  # LIST or MAP

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("AcademyViewSwitch")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        for index, (text, tip) in enumerate(
            (("List", "Every course, one after another"), ("Map", "The roadmap: what needs what"))
        ):
            button = QPushButton(text)
            button.setObjectName(f"AcademyView{text}")
            button.setCheckable(True)
            button.setToolTip(tip)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self._group.addButton(button, index)
            row.addWidget(button)
        self._group.idClicked.connect(self.changed)
        self.apply_styles()

    @property
    def current(self) -> int:
        """LIST or MAP."""
        return self._group.checkedId()

    def set_current(self, index: int) -> None:
        """Check LIST or MAP without emitting ``changed``."""
        button = self._group.button(index)
        if button is not None:
            button.setChecked(True)

    def apply_styles(self) -> None:
        """Follow the theme."""
        theme_manager.apply_style(
            self,
            f"""
            QPushButton {{
                color: {Colors.FG_SECONDARY}; background: {Colors.BG_MEDIUM};
                border: 1px solid {Colors.BORDER}; padding: 6px 16px; font-weight: bold;
            }}
            QPushButton#AcademyViewList {{ border-top-left-radius: 8px; border-bottom-left-radius: 8px; }}
            QPushButton#AcademyViewMap {{
                border-left: none; border-top-right-radius: 8px; border-bottom-right-radius: 8px;
            }}
            QPushButton:checked {{
                color: {Colors.BG_DARKEST}; background: {Colors.ACCENT_PRIMARY}; border-color: {Colors.ACCENT_PRIMARY};
            }}
            QPushButton:hover:!checked {{ color: {Colors.FG_PRIMARY}; }}
            """,
        )


class ListOrMap:
    """The catalog's body: the course list, and the roadmap map once the module offers one.

    ``pages`` goes in the window and ``switch`` in its header; the switch shows only when there
    is a map, and the catalog opens on the map.
    """

    def __init__(self, list_page: QWidget, module_id: str, on_station: Callable[[str, str], None]) -> None:
        self._list, self._module_id, self._on_station = list_page, module_id, on_station
        self.switch = ViewSwitch()
        self.switch.setVisible(False)
        self.switch.changed.connect(self.show)
        self.pages = QStackedWidget()
        self.pages.addWidget(list_page)
        self.map_view: RoadmapsView | None = None

    def set_roadmaps(self, roadmaps: Iterable[Roadmap]) -> None:
        """Draw these roadmaps (replacing any before), or go back to the list alone if none."""
        if self.map_view is not None:
            self.pages.removeWidget(self.map_view)
            self.map_view.hide()
            self.map_view.deleteLater()
            self.map_view = None
        installed = module_roadmaps(roadmaps, self._module_id)
        if installed:
            self.map_view = map_page(installed, self._module_id, self._on_station)
            self.pages.addWidget(self.map_view)
        self.switch.setVisible(self.map_view is not None)
        self.show(ViewSwitch.MAP)

    def show(self, index: int) -> None:
        """Show the list (``ViewSwitch.LIST``) or the map (``ViewSwitch.MAP``, when there is one)."""
        page = self.map_view if index == ViewSwitch.MAP and self.map_view is not None else self._list
        self.pages.setCurrentWidget(page)
        self.switch.set_current(ViewSwitch.MAP if page is self.map_view else ViewSwitch.LIST)
