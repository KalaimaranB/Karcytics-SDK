"""set_css_overrides: the public way to give an SDK button its own look."""

from karcytics_sdk.plugin.components import BioToggleButton, DangerButton


def test_a_buttons_overrides_apply_at_once(qapp):
    button = DangerButton("x")
    button.set_css_overrides("padding: 0px;")
    assert button.styleSheet() == "QPushButton { padding: 0px; }"


def test_a_toggle_buttons_overrides_join_its_theme_style(qapp):
    button = BioToggleButton("x")
    button.set_css_overrides("padding-left: 12px;")
    assert "padding-left: 12px;" in button.styleSheet()
