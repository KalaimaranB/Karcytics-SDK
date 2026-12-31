"""A plugin's theme: the Hub's live colours and fonts, pushed into the plugin's process.

`Colors`/`theme_manager` here resolve two different ways depending on which
process imports them, transparently: inside the Hub's own process (where
`karcytics.ui.theme` is importable — the Hub installs this SDK as a plain
editable dependency, not a separate `.venv`) they delegate to the Hub's real
`Colors`/`theme_manager`; inside an isolated plugin's own `.venv` (where that
module can never be imported) they fall back to `DynamicColors`, kept live
via the `theme_changed` request handler in `ui_daemon_runtime.py`. The
built-in palettes only cover a plugin run without a Hub (dev and tests); they
carry every key the Hub's `Colors` has, so a name missing from both is a bug
and raises, instead of quietly painting near-black. This is
why widgets ported into the SDK that need styling (`cyto_character.py`,
`course_complete_overlay.py`, `tutorial_overlay.py`) import `Colors`/
`theme_manager` from here directly rather than taking a style provider as a
constructor argument — one canonical widget works correctly in both
processes without either side needing to know which one it's in.
"""

import contextlib
import importlib
import sys
import weakref
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QWidget

from .signals import move_to_gui_thread

_SHORT_HEX_LEN = 3
_LINEAR_THRESHOLD = 0.03928


def _wcag_relative_luminance(hex_color: str) -> float:
    hex_color = hex_color.lstrip("#")
    if len(hex_color) == _SHORT_HEX_LEN:
        hex_color = "".join(c * 2 for c in hex_color)
    r, g, b = (int(hex_color[i : i + 2], 16) / 255 for i in (0, 2, 4))

    def linearize(c: float) -> float:
        return c / 12.92 if c <= _LINEAR_THRESHOLD else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = linearize(r), linearize(g), linearize(b)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def faded(color: QColor | str, alpha: int) -> QColor:
    """`color` at `alpha` (0 to 255), for a widget that paints a tint or a fading mark."""
    shade = QColor(color)
    shade.setAlpha(alpha)
    return shade


def get_contrast_text_color(bg_hex: str) -> str:
    """Pick whichever of near-black/near-white contrasts better against a background hex.

    Selected-item/highlight QSS paints text over the theme's *accent* color, not
    a background token — hardcoding that text color to a token like BG_DARKEST
    silently breaks wherever that token isn't actually dark (e.g. `DynamicColors
    .LIGHT`, where `BG_DARKEST` is `"#f6f8fa"`, near-white). A simple perceived-
    brightness average (no gamma correction) also isn't enough: saturated colors
    like the default cyan accent (`#00bcd4`) score as "mid-bright" under that
    formula and get white text, but WCAG's gamma-corrected relative luminance
    puts it high enough that black text is actually ~4x higher contrast. Compute
    both candidates' WCAG contrast ratios against the real background and return
    the winner, so this stays correct for any accent/background a theme picks.
    """
    bg_luminance = _wcag_relative_luminance(bg_hex)
    contrast_with_black = (bg_luminance + 0.05) / 0.05
    contrast_with_white = 1.05 / (bg_luminance + 0.05)
    return "#0d1117" if contrast_with_black >= contrast_with_white else "#ffffff"


# Keys the Hub sends that are fonts, not colours: they go to `Fonts`.
_FONT_KEYS = ("FAMILY_", "SIZE_")
# Keys a Hub theme may leave out, and the key they follow when it does.
_FOLLOWS = {
    "BG_DARKER": "BG_DARKEST",
    "ACCENT_CRITICAL": "ACCENT_DANGER",
    "ACCENT_NEGATIVE": "ACCENT_DANGER",
    "BORDER_DARK": "BG_MEDIUM",
    "BORDER_LIGHT": "FG_DISABLED",
}


def _is_theme_value(value: object) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (str, int, float)):
        return True
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


class DynamicColors:
    # The Hub's "Karcytics Default" theme, for a plugin run without a Hub.
    DARK = {
        "BG_DARKEST": "#0d1117",
        "BG_DARKER": "#0d1117",
        "BG_DARK": "#161b22",
        "BG_MEDIUM": "#21262d",
        "BG_LIGHT": "#30363d",
        "FG_PRIMARY": "#c9d1d9",
        "FG_SECONDARY": "#8b949e",
        "FG_DISABLED": "#484f58",
        "BORDER": "#30363d",
        "BORDER_DARK": "#21262d",
        "BORDER_LIGHT": "#484f58",
        "BORDER_FOCUS": "#58a6ff",
        "ACCENT_PRIMARY": "#2f81f7",
        "ACCENT_PRIMARY_HOVER": "#388bfd",
        "ACCENT_PRIMARY_PRESSED": "#0550ae",
        "ACCENT_NEGATIVE": "#f85149",
        "ACCENT_SUCCESS": "#238636",
        "ACCENT_WARNING": "#d29922",
        "ACCENT_DANGER": "#f85149",
        "ACCENT_CRITICAL": "#f85149",
        "GLOW_COLOR": "transparent",
        "SCANLINE_OPACITY": 0.0,
        "DNA_PRIMARY": "#00f2ff",
        "DNA_SECONDARY": "#a371f7",
        "CHART_COLORS": ["#2f81f7", "#238636", "#d29922", "#f85149", "#a371f7", "#00f2ff"],
    }
    LIGHT = {
        "BG_DARKEST": "#f6f8fa",
        "BG_DARKER": "#f6f8fa",
        "BG_DARK": "#ffffff",
        "BG_MEDIUM": "#f0f6fc",
        "BG_LIGHT": "#e1e4e8",
        "FG_PRIMARY": "#24292e",
        "FG_SECONDARY": "#57606a",
        "FG_DISABLED": "#959da5",
        "BORDER": "#d0d7de",
        "BORDER_DARK": "#f0f6fc",
        "BORDER_LIGHT": "#959da5",
        "BORDER_FOCUS": "#0969da",
        "ACCENT_PRIMARY": "#0969da",
        "ACCENT_PRIMARY_HOVER": "#0550ae",
        "ACCENT_PRIMARY_PRESSED": "#033d8b",
        "ACCENT_NEGATIVE": "#cf222e",
        "ACCENT_SUCCESS": "#1a7f37",
        "ACCENT_WARNING": "#9a6700",
        "ACCENT_DANGER": "#cf222e",
        "ACCENT_CRITICAL": "#cf222e",
        "GLOW_COLOR": "transparent",
        "SCANLINE_OPACITY": 0.0,
        "DNA_PRIMARY": "#00bcd4",
        "DNA_SECONDARY": "#8250df",
        "CHART_COLORS": ["#0969da", "#2da44e", "#bf8700", "#cf222e", "#8250df", "#bf3989"],
    }

    _mode = "dark"

    @classmethod
    def set_theme(cls, theme_name: str) -> None:
        cls._mode = "light" if "light" in theme_name.lower() else "dark"
        palette = cls.LIGHT if cls._mode == "light" else cls.DARK
        for k, v in palette.items():
            setattr(cls, k, v)

    @classmethod
    def update_from(cls, palette: dict[str, Any]) -> None:
        """Take the Hub's whole live theme: colours, chart colours, and fonts.

        An isolated plugin has no other way to know the Hub's actual live
        theme. Every upper-case key with a theme value is kept, so a colour
        the Hub adds later reaches plugins without an SDK change; `FAMILY_*`
        and `SIZE_*` go to `Fonts`, so plugins draw text as the Hub does.
        Keys a theme leaves out (`_FOLLOWS`) follow their base colour, so a
        light theme never keeps a dark theme's `BG_DARKER`.
        """
        for key, value in palette.items():
            if not key.isupper() or not _is_theme_value(value):
                continue
            if key.startswith(_FONT_KEYS):
                setattr(_Fonts, key, value)
            else:
                setattr(cls, key, value)
        for key, base in _FOLLOWS.items():
            if key not in palette and base in palette:
                setattr(cls, key, palette[base])


class _ColorsProxy:
    def __getattr__(self, name: str) -> Any:
        if "karcytics.ui.theme" in sys.modules:
            return getattr(sys.modules["karcytics.ui.theme"].Colors, name)
        try:
            return getattr(DynamicColors, name)
        except AttributeError:
            raise AttributeError(
                f"Colors has no {name!r}: neither the Hub's theme nor the SDK palette has it"
            ) from None

    def __setattr__(self, name: str, value: Any) -> None:
        if name.startswith("_"):
            super().__setattr__(name, value)
        elif "karcytics.ui.theme" in sys.modules:
            setattr(sys.modules["karcytics.ui.theme"].Colors, name, value)
        else:
            setattr(DynamicColors, name, value)


Colors = _ColorsProxy()
DynamicColors.set_theme("dark")


class _Fonts:
    """Mirrors the Hub's real `_Fonts` (`karcytics.ui.theme.Fonts`) closely
    enough that shared widgets (preferences pages, toasts, ...) can use the
    same `Fonts.H2`/`Fonts.BODY`/... calls in either process — see this
    module's own docstring for why `Colors`/`theme_manager` follow the same
    dual-resolution pattern. `H1`/`H2`/.../`CAPTION` are `@property`, exactly
    like the Hub's own class, so `Fonts` below must be an *instance* — a bare
    class reference would hand callers the `property` descriptor object
    instead of a `QFont`.
    """

    # The Hub's own defaults; a Hub push (`DynamicColors.update_from`) replaces them.
    SIZE_SMALL = 11
    SIZE_NORMAL = 13
    SIZE_LARGE = 18
    SIZE_XLARGE = 24
    FAMILY_UI = "Arial, Sans Serif"
    FAMILY_HEADINGS = "Arial, Sans Serif"
    FAMILY_MONO = "Monaco, 'Courier New', monospace"

    @property
    def H1(self) -> QFont:
        return QFont(self.FAMILY_HEADINGS, self.SIZE_XLARGE, QFont.Weight.Bold)

    @property
    def H2(self) -> QFont:
        return QFont(self.FAMILY_HEADINGS, self.SIZE_LARGE, QFont.Weight.Bold)

    @property
    def H3(self) -> QFont:
        return QFont(self.FAMILY_HEADINGS, self.SIZE_NORMAL, QFont.Weight.Bold)

    @property
    def BODY(self) -> QFont:
        return QFont(self.FAMILY_UI, self.SIZE_NORMAL)

    @property
    def CAPTION(self) -> QFont:
        return QFont(self.FAMILY_UI, self.SIZE_SMALL)


# Singleton instance for static-like access, mirroring the Hub's own
# `Fonts = _Fonts()` (karcytics/ui/theme.py) — see _Fonts's docstring.
Fonts = _Fonts()


class _ThemeManagerProxy(QObject):
    theme_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._local_theme_name = "Karcytics Default"
        self._dynamic_widgets: weakref.WeakKeyDictionary[Any, str] = weakref.WeakKeyDictionary()

    def subscribe(self, slot: Any) -> None:
        """Call `slot` on every theme change, the Hub's (inside the Hub) and this process's."""
        if "karcytics.ui.theme" in sys.modules:
            sys.modules["karcytics.ui.theme"].theme_manager.theme_changed.connect(slot)
        self.theme_changed.connect(slot)

    def connect(self, slot: Any) -> None:  # type: ignore[override]  # pre-3.4.0 name; released plugins call it
        """The name ``subscribe`` had before 3.4.0, kept for plugins built against it."""
        self.subscribe(slot)

    def set_theme(self, theme_name: str) -> None:
        DynamicColors.set_theme(theme_name)
        self._local_theme_name = theme_name
        # As on a Hub push (ui_daemon_runtime): refill the tracked styles, then tell listeners.
        self._apply_dynamic_styles()
        self.theme_changed.emit()

    def set_theme_name(self, theme_name: str) -> None:
        """Records the Hub's active theme name without touching the palette.

        An isolated plugin gets its colors pushed separately (see
        `DynamicColors.update_from`); the name is what picks theme-specific
        extras such as Cyto's costume (`CostumeFactory`). Without it,
        `current_theme_name` stayed "Karcytics Default" in every plugin
        process, whatever the Hub's theme.
        """
        self._local_theme_name = theme_name

    @property
    def current_theme_name(self) -> str:
        if "karcytics.ui.theme" in sys.modules:
            return sys.modules["karcytics.ui.theme"].theme_manager.current_theme_name
        return self._local_theme_name

    def apply_style(self, widget: QWidget, style_template: str) -> None:
        """Applies a dynamic stylesheet to a widget and tracks it for future
        theme changes — same contract as the Hub's real
        `ThemeManager.apply_style()`, so widgets shared between both
        processes (see this module's docstring) need no special-casing.
        """
        self._dynamic_widgets[widget] = style_template
        self._set_widget_style(widget, style_template)

    def _set_widget_style(self, widget: QWidget, style_template: str) -> None:
        if "karcytics.ui.theme" in sys.modules:
            colors_cls = sys.modules["karcytics.ui.theme"].Colors
        else:
            colors_cls = DynamicColors

        color_dict = {k: getattr(colors_cls, k) for k in dir(colors_cls) if not k.startswith("_")}

        compiled_qss = style_template
        for key, val in color_dict.items():
            compiled_qss = compiled_qss.replace(f"{{{key}}}", str(val))

        with contextlib.suppress(RuntimeError):
            widget.setStyleSheet(compiled_qss)

    def _apply_dynamic_styles(self) -> None:
        """Re-evaluates every tracked inline style — call after `DynamicColors`
        is updated so already-styled widgets pick up the new palette.
        """
        for widget, style_template in list(self._dynamic_widgets.items()):
            self._set_widget_style(widget, style_template)


theme_manager = _ThemeManagerProxy()
# Built at import time, which can happen on the Hub's background plugin loader.
move_to_gui_thread(theme_manager)


_HUB_THEME = "karcytics.ui.theme"


def resolve_theme() -> tuple[Any, Any, Any]:
    """`(Colors, Fonts, theme_manager)`: the Hub's own inside the Hub's process, else this module's.

    For SDK widgets the Hub shows in its own windows too (`components.py`), so
    they follow the Hub's fonts and theme switches there. The proxies above
    already defer colours to the Hub, but not fonts, and their own
    `theme_changed` never fires on a Hub switch. A plugin always runs
    isolated, so plugin-only code imports this module's names directly.
    """
    try:
        hub = sys.modules.get(_HUB_THEME) or importlib.import_module(_HUB_THEME)
    except ImportError:
        return Colors, Fonts, theme_manager
    return hub.Colors, hub.Fonts, hub.theme_manager
