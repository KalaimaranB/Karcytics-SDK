"""What a `TutorialOverlay` dims, and where clicks pass through it."""

from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QRegion
from PySide6.QtWidgets import QWidget

from .plugin_theme import Colors


def region_of(rects: Iterable[QRect]) -> QRegion:
    """The area `rects` cover together."""
    region = QRegion()
    for rect in rects:
        region = region.united(QRegion(rect))
    return region


def click_mask(area: QRect, holes: list[QRect], solid: Iterable[QWidget]) -> QRegion:
    """The part of the overlay that takes clicks on a step the learner can interact with.

    That is everything but the `holes`, or nothing when the step has none.
    The visible `solid` widgets (Cyto and the bubble) always do. One that is
    hidden doesn't: reserving its space would leave a dead click zone with
    nothing visibly there to explain it.
    """
    mask = QRegion(area).subtracted(region_of(holes)) if holes else QRegion()
    return mask.united(region_of(widget.geometry() for widget in solid if widget.isVisible()))


def paint_dim(painter: QPainter, area: QRect, holes: list[QRect]) -> None:
    """Dim `area` except for the `holes`, each of which gets a glowing border."""
    dim = QColor(0, 0, 0, 160)
    if not holes:
        painter.fillRect(area, dim)
        return

    # Clip the painter to everything EXCEPT the holes, then fill — never paint OVER holes.
    # This avoids CompositionMode_Clear which produces a white fill on non-translucent widgets.
    painter.setClipRegion(QRegion(area).subtracted(region_of(holes)))
    painter.fillRect(area, dim)
    painter.setClipping(False)

    # Cyan glow border around each hole
    glow_pen = QPen(QColor(88, 166, 255, 90))
    glow_pen.setWidth(8)
    painter.setPen(glow_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for hole in holes:
        painter.drawRoundedRect(hole.adjusted(-4, -4, 4, 4), 8, 8)

    solid_pen = QPen(QColor(Colors.ACCENT_PRIMARY))
    solid_pen.setWidth(2)
    painter.setPen(solid_pen)
    for hole in holes:
        painter.drawRoundedRect(hole.adjusted(-1, -1, 1, 1), 5, 5)


def repaint_opaque_widgets_under(overlay: QWidget, region: QRegion) -> None:
    """Asks opaque widgets behind `region` of the overlay to repaint themselves.

    Repainting the overlay's parent there isn't enough: Qt does not repaint
    an opaque child (WA_OpaquePaintEvent — every matplotlib canvas) sitting
    in that region: its pixels are left as they were,
    i.e. still showing the overlay's dim from the previous step. Inside
    a new spotlight hole that leaves the target mostly dimmed, fresh
    only where Cyto/the bubble moved away from (reported live on a
    histogram FlowCanvas; steps with a canvas guide shape didn't show it
    because drawing the guide redraws the canvas anyway). The widget's
    own update() does repaint it.
    """
    parent = overlay.parentWidget()
    if parent is None:
        return
    for widget in parent.findChildren(QWidget):
        if (
            widget is overlay
            or overlay.isAncestorOf(widget)
            or widget.isWindow()
            or not widget.isVisible()
            or not widget.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        ):
            continue
        top_left = widget.mapTo(parent, QPoint(0, 0))
        local = region.intersected(QRect(top_left, widget.size())).translated(-top_left)
        if not local.isEmpty():
            widget.update(local)
