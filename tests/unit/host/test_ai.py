"""The local AI helper with real sockets: which server it uses, and which it never touches."""

from __future__ import annotations

import subprocess
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from karcytics_sdk.host import ai

MODELS = b'{"object": "list", "data": []}'
REPLY = b'{"choices": [{"message": {"content": "hello from here"}}]}'
# What `python -m karcytics ai-server ... --port N` stands for: answers like the real one.
FAKE_SERVER = """
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b'{"data": []}')
    def log_message(self, *a): pass
HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
"""


@contextmanager
def _http_server(body: bytes):
    """Some other program's server, on a port of its own."""

    class Handler(BaseHTTPRequestHandler):
        def _send(self, content: bytes) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self) -> None:
            self._send(body)

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            self._send(REPLY)

        def log_message(self, *_args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def launched(monkeypatch) -> list[subprocess.Popen]:
    """The servers started: a small stand-in runs in place of the real one."""
    started: list[subprocess.Popen] = []
    popen = subprocess.Popen

    def launch(cmd, **kwargs):
        started.append(popen([sys.executable, "-c", FAKE_SERVER, cmd[cmd.index("--port") + 1]], **kwargs))
        return started[-1]

    monkeypatch.setattr(ai.subprocess, "Popen", launch)
    yield started
    for process in started:
        process.kill()
        process.wait()


@pytest.fixture
def manager(tmp_path, monkeypatch):
    (tmp_path / ".karcytics").mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    ran = []
    monkeypatch.setattr(ai.subprocess, "run", lambda *args, **_kwargs: ran.append(args))
    made = ai.AIServerManager()
    yield made
    made.stop_server()
    assert ran == []  # no other command (it used to be pkill)


def _default_port(monkeypatch, manager, port: int) -> None:
    monkeypatch.setattr(ai, "_DEFAULT_PORT", port)
    manager._port = port


def test_an_ai_server_already_running_is_used_and_left_running(manager, launched, monkeypatch):
    with _http_server(MODELS) as port:
        _default_port(monkeypatch, manager, port)
        manager._start_server_internal()
        assert manager.is_running() and launched == []
        manager.stop_server()
        assert manager.is_running()  # not ours to stop


def test_another_program_on_the_port_is_left_alone_and_ours_goes_elsewhere(manager, launched, monkeypatch):
    with _http_server(b"<html>A web page</html>") as port:
        _default_port(monkeypatch, manager, port)
        assert not manager.is_running()

        manager._start_server_internal()

        assert len(launched) == 1
        assert manager.is_running()
        assert not manager.server_url.endswith(f":{port}")
        manager.stop_server()
        launched[0].wait(timeout=5)
        assert not manager.is_running()


def test_two_starts_at_once_share_one_server(manager, launched, monkeypatch):
    with _http_server(MODELS) as port:
        pass  # a port that is free again
    _default_port(monkeypatch, manager, port)
    threads = [threading.Thread(target=manager._start_server_internal) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert len(launched) == 1
    assert manager.is_running()


def test_questions_go_to_wherever_the_server_is(manager, monkeypatch):
    monkeypatch.setattr(ai, "ai_manager", manager)
    assistant = ai.AIAssistant()  # made before the server starts, as the Hub does
    assert assistant.server_url == "http://127.0.0.1:8080"
    with _http_server(MODELS) as port:
        manager._port = port
        assert assistant.ask_question("hi")["result"] == "hello from here"
    assert ai.AIAssistant(server_url="http://example:1").server_url == "http://example:1"


def test_a_server_that_dies_reports_its_output(manager, monkeypatch):
    popen = subprocess.Popen
    monkeypatch.setattr(
        ai.subprocess, "Popen", lambda _cmd, **kw: popen([sys.executable, "-c", "raise SystemExit('no model')"], **kw)
    )
    with _http_server(MODELS) as port:
        pass
    _default_port(monkeypatch, manager, port)
    errors: list[str] = []
    manager.signals.server_error.connect(errors.append)
    manager._start_server_internal()
    assert len(errors) == 1 and "AI Server crashed" in errors[0] and "no model" in errors[0]
