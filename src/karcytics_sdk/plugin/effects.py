from PySide6.QtGui import QColor
from PySide6.QtWidgets import QGraphicsDropShadowEffect, QGraphicsItem, QWidget


def apply_glow_effect(
    widget: QWidget | QGraphicsItem, color: QColor | str, blur_radius: int = 15
) -> QGraphicsDropShadowEffect:
    """Applies a glow (DropShadow) effect to a widget and returns the effect instance."""
    glow = QGraphicsDropShadowEffect()
    glow.setBlurRadius(blur_radius)
    glow.setOffset(0, 0)
    if isinstance(color, str):
        color = QColor(color)
    glow.setColor(color)
    widget.setGraphicsEffect(glow)
    return glow
