import sys
from types import SimpleNamespace

import pytest

from karcytics_sdk.plugin.plugin_theme import (
    Colors,
    DynamicColors,
    Fonts,
    resolve_theme,
    theme_manager,
)


def test_without_a_hub_colours_come_from_the_built_in_palette():
    assert Colors.BG_DARKEST == DynamicColors.BG_DARKEST
    assert Colors.ACCENT_PRIMARY == DynamicColors.ACCENT_PRIMARY


def test_resolve_theme_outside_the_hub_gives_the_fallbacks():
    assert resolve_theme() == (Colors, Fonts, theme_manager)


def test_resolve_theme_inside_the_hub_gives_the_hubs_own(monkeypatch):
    hub = SimpleNamespace(Colors=object(), Fonts=object(), theme_manager=object())
    monkeypatch.setitem(sys.modules, "karcytics.ui.theme", hub)
    assert resolve_theme() == (hub.Colors, hub.Fonts, hub.theme_manager)


def test_fonts_start_as_the_hubs_defaults():
    assert Fonts.SIZE_SMALL == 11
    assert Fonts.FAMILY_UI == "Arial, Sans Serif"


def test_set_theme_tells_listeners_and_switches_the_palette(restore_palette):
    heard = []

    def listen():
        heard.append(Colors.BG_DARKEST)

    theme_manager.theme_changed.connect(listen)
    try:
        theme_manager.set_theme("Galactic Light")
    finally:
        theme_manager.theme_changed.disconnect(listen)
    assert heard == [DynamicColors.LIGHT["BG_DARKEST"]]
    assert theme_manager.current_theme_name == "Galactic Light"


def test_update_from_overwrites_known_keys():
    original = DynamicColors.ACCENT_PRIMARY
    try:
        DynamicColors.update_from({"ACCENT_PRIMARY": "#2f81f7"})
        assert Colors.ACCENT_PRIMARY == "#2f81f7"
    finally:
        DynamicColors.update_from({"ACCENT_PRIMARY": original})


@pytest.fixture
def restore_palette():
    """update_from changes class attributes; put the dark palette and fonts back after."""
    fonts = {k: getattr(Fonts, k) for k in ("FAMILY_UI", "FAMILY_HEADINGS", "SIZE_NORMAL")}
    yield
    DynamicColors.set_theme("dark")
    for k in [k for k in vars(DynamicColors) if k == "BRAND_NEW_COLOR"]:
        delattr(DynamicColors, k)
    for k, v in fonts.items():
        setattr(type(Fonts), k, v)


def test_update_from_takes_the_hubs_whole_theme(restore_palette):
    DynamicColors.update_from(
        {
            "ACCENT_CRITICAL": "#ff0000",
            "SCANLINE_OPACITY": 0.5,
            "CHART_COLORS": ["#111111", "#222222"],
            "BRAND_NEW_COLOR": "#123456",
            "FAMILY_UI": "Helvetica",
            "SIZE_NORMAL": 15,
        }
    )
    assert Colors.ACCENT_CRITICAL == "#ff0000"
    assert Colors.SCANLINE_OPACITY == 0.5
    assert Colors.CHART_COLORS == ["#111111", "#222222"]
    assert Colors.BRAND_NEW_COLOR == "#123456"  # a colour the Hub adds later still arrives
    assert Fonts.FAMILY_UI == "Helvetica"
    assert Fonts.BODY.pointSize() == 15


def test_keys_a_theme_leaves_out_follow_their_base_colour(restore_palette):
    """A light theme without BG_DARKER must not keep the dark theme's near-black."""
    DynamicColors.update_from({"BG_DARKEST": "#f6f8fa", "ACCENT_DANGER": "#cf222e"})
    assert Colors.BG_DARKER == "#f6f8fa"
    assert Colors.ACCENT_CRITICAL == "#cf222e"
    assert Colors.ACCENT_NEGATIVE == "#cf222e"


def test_update_from_ignores_what_is_not_a_theme_value(restore_palette):
    DynamicColors.update_from({"name": "x", "OBJECT": object(), "FLAG": True, "MIXED": [1, "a"]})
    for key in ("name", "OBJECT", "FLAG", "MIXED"):
        assert key not in vars(DynamicColors)


def test_a_colour_nobody_has_is_an_error_not_black():
    with pytest.raises(AttributeError, match="NOT_A_COLOUR"):
        _ = Colors.NOT_A_COLOUR


def test_the_built_in_palettes_have_every_key_the_hub_has():
    hub_keys = {
        "BG_DARKEST", "BG_DARKER", "BG_DARK", "BG_MEDIUM", "BG_LIGHT", "FG_PRIMARY",
        "FG_SECONDARY", "FG_DISABLED", "BORDER", "BORDER_DARK", "BORDER_LIGHT", "BORDER_FOCUS",
        "ACCENT_PRIMARY", "ACCENT_PRIMARY_HOVER", "ACCENT_PRIMARY_PRESSED", "ACCENT_SUCCESS",
        "ACCENT_WARNING", "ACCENT_DANGER", "ACCENT_CRITICAL", "GLOW_COLOR", "SCANLINE_OPACITY",
        "DNA_PRIMARY", "DNA_SECONDARY", "CHART_COLORS",
    }  # fmt: skip
    assert hub_keys <= DynamicColors.DARK.keys()
    assert DynamicColors.DARK.keys() == DynamicColors.LIGHT.keys()


def test_the_old_module_name_still_works():
    from karcytics_sdk.plugin import plugin_theme, theme_fallback

    assert theme_fallback.Colors is plugin_theme.Colors
    assert theme_fallback.theme_manager is plugin_theme.theme_manager


def test_connect_still_subscribes_for_plugins_built_before_3_4(qapp):
    from karcytics_sdk.plugin.plugin_theme import theme_manager

    seen: list[object] = []
    theme_manager.connect(lambda *args: seen.append(args))
    theme_manager.theme_changed.emit()
    assert seen
