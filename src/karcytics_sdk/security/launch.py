"""How a launch token reaches a plugin process, and the install it is bound to.

The host (the Hub, or a plugin's own UI process starting its analysis worker)
passes the launch token as the **first frame on the child's stdin**, never in an
environment variable: anything else running as the same user can read another
process's environment, but not its stdin. Only a flag travels in the
environment — :data:`LAUNCH_FRAME_ENV` set to ``"1"`` — telling the child a token
frame is waiting, so a child that was started without one never blocks reading.

The frame uses the same wire format as every other daemon frame (4-byte
big-endian length, then a msgpack map) with ``kind: "launch_token"``.

The token names an **install**: a random id kept in ``~/.karcytics/install_id``
for this user's Karcytics install. The host mints for that id and the plugin
reads it back from the same file, so a token copied to another computer (or
another user account) names the wrong install and is refused. It identifies an
install, not hardware, so a teaching lab's identical virtual machines still get
distinct ids once each one installs Karcytics.

Nothing here imports Qt, numpy or the Hub: a plugin's launch shim calls
:func:`read_launch_token` before its heavy imports.
"""

from __future__ import annotations

import os
import secrets
import struct
import sys
import tempfile
import threading
from pathlib import Path
from typing import NoReturn

import msgpack

from karcytics_sdk.security.entitlement import EntitlementError

#: Set to ``"1"`` in a child's environment when its first stdin frame is a token.
LAUNCH_FRAME_ENV = "KARCYTICS_LAUNCH_FRAME"

#: The ``kind`` of the stdin frame that carries a launch token.
LAUNCH_FRAME_KIND = "launch_token"

#: Exit code of a plugin process that refused to start (no or bad token). The
#: host reports this as a refused launch rather than as a crash.
LAUNCH_REFUSED_EXIT_CODE = 78

_HEADER = struct.Struct(">I")
#: A token is a few hundred bytes; anything far larger is not a token frame.
_MAX_FRAME_BYTES = 64 * 1024

_state_lock = threading.Lock()
_read_done = False
_token: str | None = None


class LaunchFrameError(EntitlementError):
    """The flag said a token frame was waiting, but stdin held no valid one."""


def encode_launch_frame(token: str) -> bytes:
    """The bytes a host writes first to a child's stdin to hand it ``token``."""
    payload = msgpack.packb({"kind": LAUNCH_FRAME_KIND, "token": token}, use_bin_type=True)
    return _HEADER.pack(len(payload)) + payload


def _read_exact(fd: int, num_bytes: int) -> bytes:
    """Read exactly ``num_bytes`` from a raw file descriptor.

    Reads the descriptor directly, not through ``sys.stdin.buffer``: a buffered
    reader could read past this frame and keep bytes the plugin's own frame
    reader (which may use the raw descriptor) would then never see.
    """
    chunks: list[bytes] = []
    remaining = num_bytes
    while remaining:
        chunk = os.read(fd, remaining)
        if not chunk:
            raise LaunchFrameError("stdin closed before the launch token frame was complete.")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _decode_frame(fd: int) -> str:
    (length,) = _HEADER.unpack(_read_exact(fd, _HEADER.size))
    if not 0 < length <= _MAX_FRAME_BYTES:
        raise LaunchFrameError(f"Launch token frame has an implausible length ({length} bytes).")
    try:
        frame = msgpack.unpackb(_read_exact(fd, length), raw=False)
    except (ValueError, msgpack.ExtraData) as e:
        raise LaunchFrameError(f"Launch token frame is not valid msgpack: {e}") from e
    if not isinstance(frame, dict) or frame.get("kind") != LAUNCH_FRAME_KIND:
        raise LaunchFrameError("The first stdin frame is not a launch token frame.")
    token = frame.get("token")
    if not isinstance(token, str) or not token:
        raise LaunchFrameError("Launch token frame carries no token.")
    return token


def read_launch_token(fd: int | None = None) -> str | None:
    """Return the launch token the host sent on stdin, or ``None`` if it sent none.

    Reads the frame only when :data:`LAUNCH_FRAME_ENV` is ``"1"``, and only once
    per process: later calls return the same answer without touching stdin, so
    both a plugin's launch shim and the SDK's UI runtime can call it safely. The
    flag is removed from ``os.environ`` so processes this one starts don't
    inherit it (a host that forwards the token sets it again itself).

    Raises :class:`LaunchFrameError` when the flag is set but stdin does not
    start with a valid token frame. The frame stream is then out of step, so the
    caller must not go on to read requests from it.
    """
    global _read_done, _token
    with _state_lock:
        if _read_done:
            return _token
        _read_done = True
        flagged = os.environ.pop(LAUNCH_FRAME_ENV, None) == "1"
        if not flagged:
            return None
        _token = _decode_frame(sys.stdin.fileno() if fd is None else fd)
        return _token


def inherited_launch_token() -> str | None:
    """The token this process itself was started with, if it has read one.

    A plugin's UI process forwards it to the analysis worker it starts, so the
    worker is held to the same launch without the plugin holding a minting key.
    """
    with _state_lock:
        return _token


def _reset_for_tests() -> None:
    """Forget what :func:`read_launch_token` read (tests only)."""
    global _read_done, _token
    with _state_lock:
        _read_done = False
        _token = None


def refuse_launch(reason: str) -> NoReturn:
    """Stop a plugin process that has no valid launch, saying why on stderr.

    Exits with :data:`LAUNCH_REFUSED_EXIT_CODE`. The host captures stderr and
    shows the reason alongside the failed start.
    """
    sys.stderr.write(f"Karcytics launch refused: {reason}\n")
    sys.stderr.flush()
    raise SystemExit(LAUNCH_REFUSED_EXIT_CODE)


# --- install identity -------------------------------------------------------


def install_id_path(home: Path | None = None) -> Path:
    """Where this user's install id is kept: ``~/.karcytics/install_id``."""
    return (home if home is not None else Path.home()) / ".karcytics" / "install_id"


def read_install_id(home: Path | None = None) -> str | None:
    """This install's id, or ``None`` if the host has not created one yet."""
    try:
        value = install_id_path(home).read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return value or None


def ensure_install_id(home: Path | None = None) -> str:
    """Return this install's id, creating it on first use (host side).

    The id is 128 random bits in hex. It is written atomically, so two starts
    racing to create it end up agreeing on one value.
    """
    existing = read_install_id(home)
    if existing:
        return existing
    path = install_id_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    value = secrets.token_hex(16)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".install_id.")
    try:
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(value + "\n")
        try:
            # Never replace an id another start wrote in the meantime.
            os.link(tmp, path)
        except OSError:
            # It exists already (keep it, unless it is empty or unreadable), or
            # this filesystem has no hard links.
            if read_install_id(home) is None:
                os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return read_install_id(home) or value
