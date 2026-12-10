"""A style registered with apply_style() is refilled when the theme is switched locally,
as it is when the Hub pushes a theme (ui_daemon_runtime).
"""

from __future__ import annotations

from PySide6.QtWidgets import QLabel

from karcytics_sdk.plugin.theme_fallback import DynamicColors, theme_manager


def test_set_theme_restyles_widgets_styled_with_apply_style(qapp):
    label = QLabel("x")
    theme_manager.apply_style(label, "color: {FG_SECONDARY};")
    try:
        theme_manager.set_theme("Light")
        assert DynamicColors.LIGHT["FG_SECONDARY"] in label.styleSheet()
    finally:
        theme_manager.set_theme("Karcytics Default")
    assert DynamicColors.DARK["FG_SECONDARY"] in label.styleSheet()
