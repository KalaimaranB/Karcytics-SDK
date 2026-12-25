"""Icons and art on the roadmap: a module's SVG drawn as a stencil in one colour.

The manifest carries each icon, and each stage's background art, as SVG markup
(``karcytics_sdk.academy.icons`` checked it). Only the shape counts: it is rendered once per size
and colour into an image, then filled with the colour, so one drawing works on every theme and in
every state.
"""

from __future__ import annotations

import math
from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

MAX_PX = 256  # past this, an icon is redrawn larger than any screen needs
MAX_ART_PX = 1536  # faint background art needs no more


def _render(svg: str, width: int, height: int, rgba: int) -> QImage | None:
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    if not renderer.isValid():
        return None
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, width, height))
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(image.rect(), QColor.fromRgba(rgba))
    painter.end()
    return image


@lru_cache(maxsize=256)
def stencil(svg: str, px: int, rgba: int) -> QImage | None:
    """``svg`` at ``px``×``px`` device pixels, filled with the colour ``rgba``; None if unusable."""
    return _render(svg, px, px, rgba)


@lru_cache(maxsize=24)  # art images are large: keep only a few sizes
def _art_stencil(svg: str, width: int, height: int, rgba: int) -> QImage | None:
    return _render(svg, width, height, rgba)


def _step(px: float, step: int) -> int:
    """``px`` rounded up to a multiple of ``step``, so zooming reuses a few cached sizes."""
    return max(step, step * math.ceil(px / step))


def draw_icon(painter: QPainter, svg: str, rect: QRectF, colour: QColor) -> bool:
    """Draw ``svg`` in ``rect`` (painter units) in ``colour``; False if there was nothing to draw."""
    if not svg:
        return False
    scale = painter.worldTransform().m11() * painter.device().devicePixelRatioF()
    px = min(MAX_PX, _step(rect.width() * scale, 4))
    image = stencil(svg, px, colour.rgba())
    if image is None:
        return False
    painter.drawImage(rect, image)
    return True


def art_aspect(svg: str) -> float:
    """Width over height of an SVG's view box (1 when it has none)."""
    box = _view_box(svg)
    return box.width() / box.height() if box.height() > 0 else 1.0


@lru_cache(maxsize=64)
def _view_box(svg: str) -> QRectF:
    return QSvgRenderer(QByteArray(svg.encode())).viewBoxF()


def draw_art(painter: QPainter, svg: str, rect: QRectF, colour: QColor) -> bool:
    """Draw ``svg`` covering ``rect`` (painter units, keeping its shape; the excess is cut off by
    the caller's clip) in ``colour``; False if there was nothing to draw.
    """
    if not svg or rect.width() <= 0 or rect.height() <= 0:
        return False
    aspect = art_aspect(svg)
    w = max(rect.width(), rect.height() * aspect)
    h = w / aspect
    target = QRectF(rect.center().x() - w / 2, rect.center().y() - h / 2, w, h)
    scale = painter.worldTransform().m11() * painter.device().devicePixelRatioF()
    px = min(MAX_ART_PX, _step(w * scale, 128))
    image = _art_stencil(svg, px, max(8, round(px / aspect)), colour.rgba())
    if image is None:
        return False
    painter.drawImage(target, image)
    return True
