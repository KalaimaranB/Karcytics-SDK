"""The parts of the Academy overlay that are plain functions: placement, spotlight and step markup."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QRect, QSize
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QWidget

from karcytics_sdk.plugin.overlay_placement import move_along, place
from karcytics_sdk.plugin.overlay_spotlight import click_mask, paint_dim
from karcytics_sdk.plugin.plugin_theme import Colors
from karcytics_sdk.plugin.step_markup import to_rich_text

OVERLAY = QSize(1200, 800)
BUBBLE = QSize(420, 200)


def test_without_a_target_the_pair_is_centred_side_by_side():
    placement = place(OVERLAY, BUBBLE, [], with_cyto=True)
    assert placement.cyto == QPoint(270, 200)
    assert placement.bubble == QPoint(510, 330)


def test_without_the_character_the_bubble_is_centred_alone():
    placement = place(OVERLAY, BUBBLE, [], with_cyto=False)
    assert (placement.cyto, placement.bubble) == (None, QPoint(390, 300))


@pytest.mark.parametrize("with_cyto", [True, False])
@pytest.mark.parametrize("x", range(0, 1150, 90))
@pytest.mark.parametrize("y", range(0, 780, 130))
def test_the_bubble_stays_inside_the_overlay_and_off_a_small_target(x, y, with_cyto):
    target = QRect(x, y, 60, 30)
    bubble = QRect(place(OVERLAY, BUBBLE, [target], with_cyto=with_cyto).bubble, BUBBLE)
    assert QRect(QPoint(0, 0), OVERLAY).contains(bubble)
    assert not bubble.intersects(target)


def test_a_target_wider_than_half_the_overlay_sends_cyto_to_the_left_edge():
    assert place(OVERLAY, BUBBLE, [QRect(200, 40, 800, 600)], with_cyto=True).cyto == QPoint(20, 400)


def test_a_pair_pushed_against_the_edge_is_back_in_step_when_the_drag_comes_back(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    follower = QWidget(window)
    follower.resize(100, 100)
    anchor = QPoint(300, 300)
    move_along(follower, anchor, QPoint(-900, 2000), OVERLAY)
    assert follower.pos() == QPoint(0, 700)
    move_along(follower, anchor, QPoint(10, -20), OVERLAY)
    assert follower.pos() == QPoint(310, 280)


def test_clicks_pass_through_the_holes_but_not_through_the_bubble(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    bubble, hidden = QWidget(window), QWidget(window)
    bubble.setGeometry(0, 0, 50, 50)
    hidden.setGeometry(60, 60, 20, 20)
    window.show()
    hidden.hide()
    area = QRect(0, 0, 200, 200)

    mask = click_mask(area, [QRect(40, 40, 60, 60)], (bubble, hidden))
    assert mask.contains(QPoint(45, 45))  # in the hole, but under the bubble
    assert not mask.contains(QPoint(65, 65))  # in the hole; the widget there is hidden
    assert mask.contains(QPoint(150, 150))

    without_holes = click_mask(area, [], (bubble, hidden))
    assert without_holes.contains(QPoint(10, 10)) and not without_holes.contains(QPoint(150, 150))


def test_the_holes_stay_undimmed():
    image = QImage(200, 200, QImage.Format.Format_ARGB32)
    image.fill(0xFFFFFFFF)
    painter = QPainter(image)
    paint_dim(painter, image.rect(), [QRect(50, 50, 80, 80)])
    painter.end()
    assert image.pixelColor(90, 90).lightness() == 255
    assert image.pixelColor(10, 10).lightness() < 128


def test_step_markup_becomes_html():
    html, has_link = to_rich_text("**Look** at *this*\\n`x`")
    assert not has_link
    assert html.startswith(f'<b style="color: {Colors.ACCENT_PRIMARY};">Look</b> at <i>this</i><br><code')


def test_a_link_with_a_marked_up_label_stays_a_link():
    html, has_link = to_rich_text("[the *guide*](https://example.org/a)")
    assert has_link
    assert '<a href="https://example.org/a"' in html and "the <i>guide</i></a>" in html
