"""Where Cyto and the bubble go in a `TutorialOverlay`."""

from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QRect, QSize
from PySide6.QtWidgets import QWidget

_CYTO_HEIGHT = 400
_CYTO_TO_BUBBLE = 240  # Cyto's visual right edge, where the bubble starts when they sit side by side
_EDGE = 20  # kept free at the overlay's edges
_ARM_LENGTH = 47


@dataclass(frozen=True)
class Placement:
    """Positions in the overlay's own coordinates. `cyto` is None when only the bubble has to move."""

    bubble: QPoint
    cyto: QPoint | None
    cyto_angle: float  # which way Cyto's arm points, in degrees


def place(overlay: QSize, bubble: QSize, targets: list[QRect], *, with_cyto: bool) -> Placement:
    """Beside the spotlit `targets` without covering them, or centred when there are none."""
    if targets:
        return _beside(overlay, bubble, targets, with_cyto)
    return _centred(overlay, bubble, with_cyto)


def _centred(overlay: QSize, bubble: QSize, with_cyto: bool) -> Placement:
    if not with_cyto:
        # No character to pair with — the bubble is centred alone.
        alone = QPoint(
            max(10, (overlay.width() - bubble.width()) // 2), max(10, (overlay.height() - bubble.height()) // 2)
        )
        return Placement(bubble=alone, cyto=None, cyto_angle=0)

    # Cyto and the bubble side by side, the pair centred.
    pair_height = max(_CYTO_HEIGHT, bubble.height())
    x = max(10, (overlay.width() - (_CYTO_TO_BUBBLE + bubble.width())) // 2)
    y = max(10, (overlay.height() - pair_height) // 2)
    return Placement(
        # shift bubble slightly down for balance
        bubble=QPoint(x + _CYTO_TO_BUBBLE, y + (pair_height - bubble.height()) // 2 + 30),
        cyto=QPoint(x, y + (pair_height - _CYTO_HEIGHT) // 2),
        cyto_angle=10,  # Point towards bubble
    )


def _beside(overlay: QSize, bubble: QSize, targets: list[QRect], with_cyto: bool) -> Placement:
    cyto = _cyto_beside(overlay, targets)
    return Placement(
        bubble=_bubble_near(cyto, overlay, bubble, targets, with_cyto),
        cyto=cyto,
        cyto_angle=_angle_to(targets[0].center(), cyto),
    )


def _cyto_beside(overlay: QSize, targets: list[QRect]) -> QPoint:
    # Compute the union bounding box of ALL targets to ensure Cyto avoids all of them
    union = targets[0]
    for target in targets[1:]:
        union = union.united(target)

    # If any target is massive (like the plot canvas), move Cyto to the left sidebar
    if any(target.width() > overlay.width() * 0.5 for target in targets):
        return QPoint(20, max(20, overlay.height() - 400))

    x = union.x() + union.width() + 40
    y = max(20, targets[0].y() - 120)
    # If not enough room on the right, try the left
    if x + 320 > overlay.width():
        x = union.x() - 350
        # If not enough room on the left either, put Cyto above or below the entire block
        if x < _EDGE:
            x = max(20, union.x() + (union.width() // 2) - 150)
            if union.y() + union.height() + 400 < overlay.height():
                y = union.y() + union.height() + 40
            else:
                y = max(20, union.y() - 400)
    return QPoint(x, y)


def _angle_to(target: QPoint, cyto: QPoint) -> float:
    """The angle that points Cyto's arm at `target`."""
    dx = target.x() - (cyto.x() + 150 + 25)
    dy = target.y() - (cyto.y() + 250 + 10)
    distance = math.hypot(dx, dy)
    angle = math.degrees(math.atan2(dy, dx))
    if distance > _ARM_LENGTH:
        return angle + math.degrees(math.acos(min(1.0, _ARM_LENGTH / distance)))
    return angle + 90


def _bubble_near(cyto: QPoint, overlay: QSize, bubble: QSize, targets: list[QRect], with_cyto: bool) -> QPoint:
    x = cyto.x()
    # Below Cyto by default. With the character off, the bubble takes Cyto's
    # spot beside the target (Cyto's face sits ~120px below the widget's top)
    # rather than hanging a whole character's height below it.
    y = cyto.y() + (370 if with_cyto else 120)

    # Clamp to screen
    if x + bubble.width() > overlay.width():
        x = overlay.width() - bubble.width() - 20
    if y + bubble.height() > overlay.height():
        if with_cyto:
            # If placing below Cyto pushes it off-screen, place it above Cyto's visible face.
            # Cyto's face is around y=150. We want the bottom of the bubble to be above
            # y=150, leaving a small gap.
            y = max(10, cyto.y() + 130 - bubble.height())
        else:
            y = max(10, overlay.height() - bubble.height() - 20)

    # Keep bubble out of spotlight holes (unless hole is huge)
    wanted = QRect(QPoint(x, y), bubble)
    for target in targets:
        if target.width() > overlay.width() * 0.6 or target.height() > overlay.height() * 0.6:
            continue  # Ignore massive holes like FlowCanvas
        if wanted.intersects(target):
            if target.x() > overlay.width() / 2:
                x = min(x, target.x() - bubble.width() - 20)
            else:
                x = max(x, target.right() + 20)

    return QPoint(max(10, min(x, overlay.width() - bubble.width() - 10)), y)


def move_along(widget: QWidget, anchor: QPoint, total_delta: QPoint, bounds: QSize) -> None:
    """Moves `widget` to `anchor + total_delta`, clamped to the overlay's `bounds`.

    Used to carry Cyto/the bubble along when the OTHER one of the pair
    is dragged, so they move together as a rigid unit. `anchor` is
    `widget`'s OWN position from when the drag started (see
    `TutorialOverlay._on_user_drag_started`) and `total_delta` is the
    total offset the actively-dragged widget has moved since then (see
    `DraggableMixin._handle_drag_move`) — recomputing from these two
    every time, rather than adding this frame's delta onto wherever
    `widget` last ended up, means a clamp on one widget near an edge
    can never permanently desync it from the other: as soon as the drag
    moves back into an unclamped region, both widgets are exactly back
    in their original relative positions.
    """
    new_pos = anchor + total_delta
    new_pos.setX(min(max(0, new_pos.x()), max(0, bounds.width() - widget.width())))
    new_pos.setY(min(max(0, new_pos.y()), max(0, bounds.height() - widget.height())))
    widget.move(new_pos)
