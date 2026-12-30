"""What an assistant action hands back, and how it is sent: text, compact JSON and pictures.

Also where a result is cleaned of what the user doesn't share (sample names,
pictures) before it leaves the module. See agent.py.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt

from .agent_policy import SampleAliases

# What one result may carry across the pipe. A plot image at the size an
# assistant reads without shrinking it is a few hundred KB as PNG; this cap
# only stops a runaway result from stalling the control pipe.
MAX_RESULT_BYTES = 12 * 1024 * 1024
MAX_TEXT_CHARS = 200_000


class ResultTooLargeError(ValueError):
    """A result over `MAX_TEXT_CHARS` that would be broken JSON if it were cut."""

    def __init__(self, size: int) -> None:
        super().__init__(
            f"The result is {size} characters, over the limit of {MAX_TEXT_CHARS}, so none of it was sent. "
            "Ask for less: fewer events, channels, bins or samples."
        )


@dataclass(frozen=True)
class AgentImage:
    """An image in an action's result. Build one with `from_qimage` or `from_widget`."""

    data: bytes
    mime_type: str = "image/png"

    @classmethod
    def from_qimage(cls, image: Any, max_side: int | None = None) -> AgentImage:
        """Encode a `QImage` as PNG, scaled down so its long side is at most `max_side`."""
        if max_side and max(image.width(), image.height()) > max_side:
            image = image.scaled(
                max_side,
                max_side,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        array = QByteArray()
        buffer = QBuffer(array)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        buffer.close()
        return cls(bytes(array.data()))

    @classmethod
    def from_widget(cls, widget: Any, max_side: int | None = None) -> AgentImage:
        """Capture a widget exactly as it is drawn on screen."""
        return cls.from_qimage(widget.grab().toImage(), max_side=max_side)


@dataclass
class AgentResult:
    """A result with several parts, for example a plot image and a summary of it."""

    parts: list[Any] = field(default_factory=list)


def without_pictures(value: AgentImage | AgentResult) -> AgentResult | str:
    if isinstance(value, AgentImage):
        return "(The picture was left out: the user does not share pictures.)"
    kept = [part for part in value.parts if not isinstance(part, AgentImage)]
    if len(kept) < len(value.parts):
        kept.append("(Pictures were left out: the user does not share pictures.)")
    return AgentResult(kept)


def redacted(value: Any, aliases: SampleAliases) -> Any:
    """`value` with every sample name replaced, in text, in keys and at any depth."""
    if isinstance(value, AgentResult):
        return AgentResult([redacted(part, aliases) for part in value.parts])
    if value is None or isinstance(value, AgentImage):
        return value
    if isinstance(value, str):
        return aliases.redact(value)
    # Through JSON first: a name can sit in a path, a set or an array of text, which only becomes text there.
    return _redacted_json(json.loads(_to_json(value)), aliases)


def _redacted_json(value: Any, aliases: SampleAliases) -> Any:
    if isinstance(value, str):
        return aliases.redact(value)
    if isinstance(value, list):
        return [_redacted_json(item, aliases) for item in value]
    if not isinstance(value, dict):
        return value
    out: dict[str, Any] = {}
    for key, item in value.items():
        shown = aliases.redact(key)
        # Something else may already be called what an alias is ("S1"): keep both entries.
        unique, copy = shown, 2
        while unique in out:
            unique, copy = f"{shown} ({copy})", copy + 1
        out[unique] = _redacted_json(item, aliases)
    return out


def error_result(message: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _content_item(value: Any) -> dict[str, Any]:
    if isinstance(value, AgentImage):
        return {"type": "image", "data": base64.b64encode(value.data).decode("ascii"), "mimeType": value.mime_type}
    text = value if isinstance(value, str) else _to_json(value)
    if len(text) > MAX_TEXT_CHARS:
        if not isinstance(value, str) or _is_json(text):
            raise ResultTooLargeError(len(text))
        text = text[:MAX_TEXT_CHARS] + f"\n… (cut at {MAX_TEXT_CHARS} characters)"
    return {"type": "text", "text": text}


def _to_json(value: Any) -> str:
    # Compact: indentation is most of the length of a long list, and the assistant pays for it.
    return json.dumps(value, separators=(",", ":"), default=_json_default, ensure_ascii=False)


def _is_json(text: str) -> bool:
    if text.lstrip()[:1] not in ("{", "["):
        return False
    try:
        json.loads(text)
    except ValueError:
        return False
    return True


def _json_default(value: Any) -> Any:
    # numpy scalars and arrays, paths, sets: whatever an analysis naturally hands back.
    if hasattr(value, "tolist"):
        return value.tolist()
    if hasattr(value, "item"):
        return value.item()
    if isinstance(value, (set, frozenset, tuple)):
        return list(value)
    return str(value)


def to_wire_result(value: Any) -> dict[str, Any]:
    """Turn what a handler returned into the wire result. Raises `ValueError` when it is too large."""
    parts: Iterable[Any]
    if isinstance(value, AgentResult):
        parts = value.parts
    elif value is None:
        parts = ["Done."]
    else:
        parts = [value]
    content = [_content_item(part) for part in parts]
    size = sum(len(item.get("data", "")) + len(item.get("text", "")) for item in content)
    if size > MAX_RESULT_BYTES:
        raise ValueError(f"result is {size // 1024} KB, over the {MAX_RESULT_BYTES // (1024 * 1024)} MB limit")
    return {"content": content, "isError": False}


__all__ = [
    "AgentImage",
    "AgentResult",
    "ResultTooLargeError",
    "error_result",
    "redacted",
    "to_wire_result",
    "without_pictures",
]
