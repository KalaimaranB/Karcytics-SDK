"""The JSON Schema subset an assistant action's inputs are checked against.

Kept small on purpose: what an action needs to reject a malformed call with a
message the assistant can act on. Anything else in a schema is passed to the
assistant but not enforced; the handler checks it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from difflib import get_close_matches
from typing import Any

_TYPE_CHECKS: dict[str, Callable[[Any], bool]] = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
    "null": lambda v: v is None,
}


def _check_number(value: Any, schema: dict[str, Any], path: str) -> list[str]:
    problems = []
    if "minimum" in schema and value < schema["minimum"]:
        problems.append(f"{path} must be at least {schema['minimum']}")
    if "maximum" in schema and value > schema["maximum"]:
        problems.append(f"{path} must be at most {schema['maximum']}")
    return problems


def _check_string(value: str, schema: dict[str, Any], path: str) -> list[str]:
    problems = []
    if "minLength" in schema and len(value) < schema["minLength"]:
        problems.append(f"{path} must have at least {schema['minLength']} characters")
    if "maxLength" in schema and len(value) > schema["maxLength"]:
        problems.append(f"{path} must have at most {schema['maxLength']} characters")
    return problems


def _check_array(value: list[Any], schema: dict[str, Any], path: str) -> list[str]:
    problems = []
    if "minItems" in schema and len(value) < schema["minItems"]:
        problems.append(f"{path} needs at least {schema['minItems']} items")
    if "maxItems" in schema and len(value) > schema["maxItems"]:
        problems.append(f"{path} allows at most {schema['maxItems']} items")
    if isinstance(schema.get("items"), dict):
        for i, item in enumerate(value):
            problems.extend(validate_arguments(item, schema["items"], f"{path}[{i}]"))
    return problems


def _unknown_argument(key: str, known: Iterable[str], path: str) -> str:
    """Name an argument that isn't in the schema, the known one it most resembles, and all known ones."""
    by_lower = {name.lower(): name for name in known}
    close = get_close_matches(str(key).lower(), by_lower, n=1)
    hint = f" (did you mean '{by_lower[close[0]]}'?)" if close else ""
    listed = ", ".join(by_lower.values()) or "none"
    return f"{path}.{key} is not a known argument{hint}. Known arguments: {listed}"


def _check_object(value: dict[str, Any], schema: dict[str, Any], path: str) -> list[str]:
    properties = schema.get("properties", {})
    problems = [f"{path}.{key} is required" for key in schema.get("required", []) if key not in value]
    for key, item in value.items():
        if key in properties:
            problems.extend(validate_arguments(item, properties[key], f"{path}.{key}"))
        elif schema.get("additionalProperties") is False:
            problems.append(_unknown_argument(key, properties, path))
    return problems


def validate_arguments(value: Any, schema: dict[str, Any], path: str = "arguments") -> list[str]:
    """Check `value` against the JSON Schema subset actions use.

    Covers type (one or a list), properties, required, additionalProperties
    false, enum, minimum/maximum, minLength/maxLength, items, minItems/maxItems.
    Anything else in a schema is passed to the assistant but not enforced
    here; the handler checks it.
    """
    expected = schema.get("type")
    if expected is not None:
        types = expected if isinstance(expected, list) else [expected]
        if not any(_TYPE_CHECKS.get(t, lambda _v: True)(value) for t in types):
            return [f"{path} must be {' or '.join(types)}, got {type(value).__name__}"]
    problems: list[str] = []
    if "enum" in schema and value not in schema["enum"]:
        problems.append(f"{path} must be one of {schema['enum']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        problems.extend(_check_number(value, schema, path))
    elif isinstance(value, str):
        problems.extend(_check_string(value, schema, path))
    elif isinstance(value, list):
        problems.extend(_check_array(value, schema, path))
    elif isinstance(value, dict):
        problems.extend(_check_object(value, schema, path))
    return problems


__all__ = ["validate_arguments"]
