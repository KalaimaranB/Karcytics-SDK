"""The old name of `plugin_theme`, kept so plugins that import it keep working.

It was never a fallback: inside a plugin these are the Hub's live colours and
fonts. New code imports `karcytics_sdk.plugin.plugin_theme`.
"""

from .plugin_theme import (
    Colors,
    DynamicColors,
    Fonts,
    get_contrast_text_color,
    resolve_theme,
    theme_manager,
)

__all__ = [
    "Colors",
    "DynamicColors",
    "Fonts",
    "get_contrast_text_color",
    "resolve_theme",
    "theme_manager",
]
