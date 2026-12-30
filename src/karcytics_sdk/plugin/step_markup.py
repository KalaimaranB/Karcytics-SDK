"""The small markup course steps are written in, turned into the rich text a QLabel shows."""

from __future__ import annotations

import re

from .plugin_theme import Colors


def to_rich_text(text: str) -> tuple[str, bool]:
    r"""`text` as HTML in the current theme's colours, and whether it has a link.

    Knows ``\n``, ``---``, ``[label](url)``, ``**bold**``, ``*italic*``, ``_italic_`` and `` `code` ``.
    """
    # Replace newlines with <br>
    text = text.replace("\\n", "<br>")

    # Replace --- with a styled horizontal rule
    text = re.sub(r"---", f'<hr style="border: none; border-top: 1px solid {Colors.BORDER}; margin: 8px 0;">', text)

    # Replace [label](url) with a real, clickable link — must run before
    # the bold/italic passes below since a label could otherwise get
    # partially consumed by them.
    text, link_count = re.subn(
        r"\[([^\]]+)\]\((https?://[^\s)]+)\)",
        f'<a href="\\2" style="color: {Colors.ACCENT_PRIMARY};">\\1</a>',
        text,
    )

    # Replace **text** with highlighted accent color
    text = re.sub(r"\*\*(.*?)\*\*", f'<b style="color: {Colors.ACCENT_PRIMARY};">\\1</b>', text)
    # Replace *text* or _text_ with italic
    text = re.sub(r"\*(.*?)\*", r"<i>\1</i>", text)
    text = re.sub(r"_(.*?)_", r"<i>\1</i>", text)
    # Replace `text` with inline code style
    text = re.sub(
        r"`(.*?)`",
        f'<code style="color: {Colors.FG_PRIMARY}; background-color: {Colors.BG_MEDIUM}; padding: 2px 4px; border-radius: 3px;">\\1</code>',
        text,
    )
    return text, link_count > 0
