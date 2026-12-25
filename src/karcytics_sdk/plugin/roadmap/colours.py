"""Small colour helpers for widgets that paint themselves."""

from __future__ import annotations

from PySide6.QtGui import QColor


def mix(a: QColor, b: QColor, v: float, alpha: float = 1.0) -> QColor:
    """`a` turning into `b` as `v` goes from 0 to 1, at opacity `alpha`."""
    return QColor.fromRgbF(
        a.redF() + (b.redF() - a.redF()) * v,
        a.greenF() + (b.greenF() - a.greenF()) * v,
        a.blueF() + (b.blueF() - a.blueF()) * v,
        alpha,
    )


def with_alpha(colour: QColor, alpha: float) -> QColor:
    """A copy of `colour` at opacity `alpha` (clamped to 0–1)."""
    out = QColor(colour)
    out.setAlphaF(max(0.0, min(1.0, alpha)))
    return out
