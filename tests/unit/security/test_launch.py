"""The launch token's stdin frame, the install id, and a refused launch."""

import os
import struct

import msgpack
import pytest

from karcytics_sdk.security import launch
from karcytics_sdk.security.launch import (
    LAUNCH_FRAME_ENV,
    LAUNCH_REFUSED_EXIT_CODE,
    LaunchFrameError,
    encode_launch_frame,
    ensure_install_id,
    inherited_launch_token,
    install_id_path,
    read_install_id,
    read_launch_token,
    refuse_launch,
)


@pytest.fixture(autouse=True)
def _fresh_state(monkeypatch):
    monkeypatch.delenv(LAUNCH_FRAME_ENV, raising=False)
    launch._reset_for_tests()
    yield
    launch._reset_for_tests()


def _pipe_with(data: bytes, *, close: bool = True) -> int:
    read_fd, write_fd = os.pipe()
    os.write(write_fd, data)
    if close:
        os.close(write_fd)
    return read_fd


def test_reads_the_token_frame_when_flagged(monkeypatch):
    monkeypatch.setenv(LAUNCH_FRAME_ENV, "1")
    fd = _pipe_with(encode_launch_frame("tok.sig") + b"NEXT")
    try:
        assert read_launch_token(fd) == "tok.sig"
        # Exactly one frame was taken: the next request's bytes are untouched.
        assert os.read(fd, 10) == b"NEXT"
    finally:
        os.close(fd)


def test_flag_is_removed_so_children_do_not_inherit_it(monkeypatch):
    monkeypatch.setenv(LAUNCH_FRAME_ENV, "1")
    fd = _pipe_with(encode_launch_frame("tok.sig"))
    try:
        read_launch_token(fd)
    finally:
        os.close(fd)
    assert LAUNCH_FRAME_ENV not in os.environ


def test_reads_once_then_answers_from_memory(monkeypatch):
    monkeypatch.setenv(LAUNCH_FRAME_ENV, "1")
    fd = _pipe_with(encode_launch_frame("tok.sig") + b"REST")
    try:
        assert read_launch_token(fd) == "tok.sig"
        assert read_launch_token(fd) == "tok.sig"
        assert inherited_launch_token() == "tok.sig"
        assert os.read(fd, 10) == b"REST"
    finally:
        os.close(fd)


def test_without_the_flag_nothing_is_read():
    # The write end stays open: a read here would block, failing the test by hanging.
    read_fd, write_fd = os.pipe()
    try:
        assert read_launch_token(read_fd) is None
        assert inherited_launch_token() is None
    finally:
        os.close(read_fd)
        os.close(write_fd)


def test_flag_set_but_stdin_closed_is_an_error(monkeypatch):
    monkeypatch.setenv(LAUNCH_FRAME_ENV, "1")
    fd = _pipe_with(b"")
    try:
        with pytest.raises(LaunchFrameError, match="closed"):
            read_launch_token(fd)
    finally:
        os.close(fd)


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        ({"kind": "request", "method": "ping"}, "not a launch token frame"),
        ({"kind": "launch_token"}, "carries no token"),
        ({"kind": "launch_token", "token": ""}, "carries no token"),
        (["not", "a", "map"], "not a launch token frame"),
    ],
)
def test_a_wrong_first_frame_is_an_error(monkeypatch, payload, match):
    monkeypatch.setenv(LAUNCH_FRAME_ENV, "1")
    body = msgpack.packb(payload, use_bin_type=True)
    fd = _pipe_with(struct.pack(">I", len(body)) + body)
    try:
        with pytest.raises(LaunchFrameError, match=match):
            read_launch_token(fd)
    finally:
        os.close(fd)


def test_an_implausible_length_is_refused_without_reading_it(monkeypatch):
    monkeypatch.setenv(LAUNCH_FRAME_ENV, "1")
    fd = _pipe_with(struct.pack(">I", 50 * 1024 * 1024), close=False)
    try:
        with pytest.raises(LaunchFrameError, match="implausible length"):
            read_launch_token(fd)
    finally:
        os.close(fd)


def test_refuse_launch_exits_with_the_refused_code(capsys):
    with pytest.raises(SystemExit) as exc:
        refuse_launch("no token")
    assert exc.value.code == LAUNCH_REFUSED_EXIT_CODE
    assert "Karcytics launch refused: no token" in capsys.readouterr().err


def test_install_id_is_created_once_and_read_back(tmp_path):
    assert read_install_id(tmp_path) is None
    first = ensure_install_id(tmp_path)
    assert len(first) == 32
    int(first, 16)  # hex
    assert ensure_install_id(tmp_path) == first
    assert read_install_id(tmp_path) == first
    assert install_id_path(tmp_path) == tmp_path / ".karcytics" / "install_id"


def test_an_existing_install_id_is_never_replaced(tmp_path):
    path = install_id_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("abc123\n", encoding="ascii")
    assert ensure_install_id(tmp_path) == "abc123"
    assert path.read_text(encoding="ascii") == "abc123\n"
    assert [p.name for p in path.parent.iterdir()] == ["install_id"]


def test_an_empty_install_id_file_counts_as_missing(tmp_path):
    path = install_id_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("\n", encoding="ascii")
    assert read_install_id(tmp_path) is None


def test_an_empty_install_id_file_is_replaced_by_a_real_id(tmp_path):
    path = install_id_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("", encoding="ascii")
    value = ensure_install_id(tmp_path)
    assert value
    assert read_install_id(tmp_path) == value
    assert ensure_install_id(tmp_path) == value
