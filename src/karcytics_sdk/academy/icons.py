"""Station icons for Academy roadmaps: small SVGs a module draws and ships inside its manifest.

A module keeps its icons as ``.svg`` files outside its package (they are only needed to build the
manifest), names one on a node or stage (``icon="gate"``), and runs ``with_icons`` before writing
the manifest. The manifest then carries the markup, so the Hub needs no other file.

The Hub draws an icon as a stencil in the station's colour: only the shape (its alpha) counts, so
draw with any opaque stroke or fill on a transparent 24×24 canvas.

An icon is checked to be plain, small SVG: no scripts, no embedded documents, no links that would
load something from elsewhere.
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .roadmaps import Roadmap

MAX_ICON_BYTES = 12_000  # a line icon is a few hundred bytes
_FORBIDDEN = ("<script", "<foreignobject", "<!entity", "<!doctype", "<image", "javascript:", "data:")
_LINK = re.compile(r"""href\s*=\s*["'](?!#)""", re.IGNORECASE)
_PROLOGUE = re.compile(r"<\?xml[^>]*\?>|<!--.*?-->", re.DOTALL)
_BETWEEN_TAGS = re.compile(r">\s+<")
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")


class IconError(ValueError):
    """An icon that can't be used, with the reason."""


def check_icon(value: object, what: str = "icon") -> str:
    """``value`` if it is empty or usable SVG markup. Raises IconError."""
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        raise IconError(f"{what} must be SVG text")
    if len(value.encode()) > MAX_ICON_BYTES:
        raise IconError(f"{what} is larger than {MAX_ICON_BYTES} bytes")
    text = value.strip()
    lowered = text.lower()
    if not lowered.startswith("<svg") or not lowered.endswith("</svg>"):
        raise IconError(f"{what} must be a single <svg> element")
    bad = next((word for word in _FORBIDDEN if word in lowered), None)
    if bad is not None:
        raise IconError(f"{what} contains '{bad}'")
    if _LINK.search(text):
        raise IconError(f"{what} links outside itself")
    return text


def load_icon(path: Path) -> str:
    """The icon in the ``.svg`` file at ``path``, compacted for a manifest. Raises IconError."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise IconError(f"can't read icon {path.name}: {exc}") from exc
    compact = _BETWEEN_TAGS.sub("><", _PROLOGUE.sub("", raw)).strip()
    return check_icon(compact, f"icon {path.name}")


def resolve_icon(value: str, folder: Path) -> str:
    """``value`` as markup: a name (``"gate"``) is read from ``folder/gate.svg``. Raises IconError."""
    if not value or value.lstrip().startswith("<"):
        return check_icon(value)
    if not _NAME.fullmatch(value):
        raise IconError(f"icon name '{value}' must be lower-case letters, digits, '-' or '_'")
    return load_icon(folder / f"{value}.svg")


def with_icons(roadmap: Roadmap, folder: Path) -> Roadmap:
    """The roadmap with every icon name on it, its stages and nodes replaced by the SVG in ``folder``.

    The Hub's map draws a stage's icon on its badge and the roadmap's on its trophy, so with icons
    a roadmap needs no emoji (``badge_icon``) at all.
    """
    stages = tuple(
        replace(
            stage,
            icon=resolve_icon(stage.icon, folder),
            art=resolve_icon(stage.art, folder),
            nodes=tuple(replace(node, icon=resolve_icon(node.icon, folder)) for node in stage.nodes),
        )
        for stage in roadmap.stages
    )
    return replace(roadmap, icon=resolve_icon(roadmap.icon, folder), stages=stages)
