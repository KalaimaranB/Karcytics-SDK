"""The SDK's buttons: a compact size for toolbars and forms, and toggle overrides."""

from __future__ import annotations

from karcytics_sdk.plugin.components import BioButton, BioToggleButton, SecondaryButton
from karcytics_sdk.plugin.theme_fallback import DynamicColors, Fonts, theme_manager


def test_a_compact_button_is_small_and_follows_the_theme(qapp):
    button = BioButton("+", variant="secondary", compact=True)
    style = button.styleSheet()
    assert "padding: 2px 8px" in style
    assert f"font-size: {Fonts.SIZE_SMALL}px" in style
    try:
        theme_manager.set_theme("Light")
        assert DynamicColors.LIGHT["BG_MEDIUM"] in button.styleSheet()
    finally:
        theme_manager.set_theme("Karcytics Default")


def test_full_size_buttons_are_unchanged(qapp):
    assert "padding: 10px 20px" in SecondaryButton("Save").styleSheet()


def test_a_toggle_buttons_overrides_reach_its_stylesheet(qapp):
    toggle = BioToggleButton("Tab")
    toggle.custom_css_overrides = "min-width: 90px;"
    toggle._apply_theme_styles()
    assert "min-width: 90px;" in toggle.styleSheet()
    assert "custom_css_overrides" not in toggle.styleSheet()
