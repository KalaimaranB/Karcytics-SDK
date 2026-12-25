"""Reading a roadmap manifest's fields: each check names what is wrong in a ``RoadmapError``."""

from __future__ import annotations

from typing import Any, cast

from .icons import IconError, check_icon


class RoadmapError(ValueError):
    """A roadmap or manifest that can't be used, with the reason."""


def _text(value: Any, what: str, *, required: bool = False) -> str:
    if value is None or value == "":
        if required:
            raise RoadmapError(f"{what} is missing")
        return ""
    if not isinstance(value, str):
        raise RoadmapError(f"{what} must be text")
    return value


def _icon(value: Any, what: str) -> str:
    try:
        return check_icon(value, what)
    except IconError as exc:
        raise RoadmapError(str(exc)) from exc


def _choice(value: Any, allowed: tuple[str, ...], what: str) -> str:
    if value not in allowed:
        raise RoadmapError(f"{what} must be one of {', '.join(allowed)}")
    return cast(str, value)


def _whole(value: Any, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise RoadmapError(f"{what} must be a whole number")
    return value


def _ids(value: Any, what: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise RoadmapError(f"{what} must be a list of ids")
    return tuple(value)
