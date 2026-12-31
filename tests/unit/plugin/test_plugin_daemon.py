"""Unit tests for karcytics_sdk.plugin.daemon.PluginDaemon."""

import importlib.util
import os
import py_compile
import subprocess
import sys
from pathlib import Path

import pytest

from karcytics_sdk.plugin.daemon import PluginDaemon, PluginUIDaemon
from karcytics_sdk.plugin.worker_env import build_worker_env, cache_env


@pytest.mark.parametrize("cls", [PluginDaemon, PluginUIDaemon])
def test_resolve_python_executable_refuses_hub_fallback_when_frozen(cls, monkeypatch):
    """A shipped (frozen) build must never run an installed plugin under the
    Hub's own interpreter: that re-breaks process isolation and, under macOS
    library validation, crashes loading the plugin's unsigned native code.
    When no per-plugin .venv interpreter exists, the resolver raises in a
    frozen build and only falls back to sys.executable when running from source.
    """
    daemon = cls("no_such_plugin_without_a_venv")

    # Running from source: the dev's own interpreter is an acceptable fallback.
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert daemon._resolve_plugin_python_executable() == Path(sys.executable)

    # Shipped build: refuse to borrow the Hub interpreter.
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    with pytest.raises(FileNotFoundError, match="must run in its own environment"):
        daemon._resolve_plugin_python_executable()


def test_build_worker_env_strips_frozen_hub_library_paths(monkeypatch):
    """A PyInstaller-frozen Hub sets DYLD_*/QT_*/PYTHONHOME so its own
    bootloader finds the Qt/Python it bundles inside the .app. A plugin
    worker is a completely separate interpreter with its own venv and its
    own real PySide6 — inheriting these unmodified made the worker's dynamic
    linker load the Hub's bundled Qt frameworks *alongside* its own,
    producing objc class collisions and a fatal "Could not load the Qt
    platform plugin" the moment the worker touched any Qt API.
    """
    monkeypatch.setenv("DYLD_LIBRARY_PATH", "/some/Karcytics.app/Contents/Frameworks")
    monkeypatch.setenv("DYLD_FRAMEWORK_PATH", "/some/Karcytics.app/Contents/Frameworks")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/some/karcytics/lib")
    monkeypatch.setenv("QT_PLUGIN_PATH", "/some/Karcytics.app/Contents/Frameworks/PySide6/Qt6/plugins")
    monkeypatch.setenv("PYTHONHOME", "/some/Karcytics.app/Contents/Frameworks")
    monkeypatch.setenv("SOME_UNRELATED_VAR", "kept")

    env = build_worker_env({"KARCYTICS_PLUGIN_ID": "flow_cytometry"})

    for var in (
        "DYLD_LIBRARY_PATH",
        "DYLD_FRAMEWORK_PATH",
        "LD_LIBRARY_PATH",
        "QT_PLUGIN_PATH",
        "PYTHONHOME",
    ):
        assert var not in env, f"{var} must be stripped from the worker subprocess environment"

    assert env["SOME_UNRELATED_VAR"] == "kept"
    assert env["KARCYTICS_PLUGIN_ID"] == "flow_cytometry"


@pytest.fixture
def mock_daemon_script(tmp_path):
    """Create a temporary Python script that acts as a mock daemon worker."""
    script_path = tmp_path / "mock_worker.py"
    code = """
import sys
import struct
import time
import msgpack

def write_frame(data):
    payload = msgpack.packb(data, use_bin_type=True)
    header = struct.pack('>I', len(payload))
    sys.stdout.buffer.write(header + payload)
    sys.stdout.buffer.flush()

def read_frame():
    header = sys.stdin.buffer.read(4)
    if not header or len(header) < 4:
        return None
    length = struct.unpack('>I', header)[0]
    payload = sys.stdin.buffer.read(length)
    return msgpack.unpackb(payload, raw=False)

def main():
    write_frame({"status": "ready"})
    while True:
        frame = read_frame()
        if not frame:
            break
        method = frame.get("method")
        kwargs = frame.get("kwargs", {})

        if method == "exit":
            break
        elif method == "ping":
            write_frame({"status": "pong"})
        elif method == "echo":
            write_frame({"status": "ok", "echo": kwargs.get("msg")})
        elif method == "crash":
            sys.exit(1)
        elif method == "slow":
            time.sleep(0.5)
            write_frame({"status": "ok", "done": True})
        elif method == "large_slow":
            payload = msgpack.packb({"status": "ok", "blob": "x" * 500000}, use_bin_type=True)
            header = struct.pack(">I", len(payload))
            full = header + payload
            chunk_size = 8192
            for i in range(0, len(full), chunk_size):
                sys.stdout.buffer.write(full[i:i + chunk_size])
                sys.stdout.buffer.flush()
                time.sleep(0.01)
        else:
            write_frame({"error": f"Unknown method {method}"})

if __name__ == "__main__":
    main()
"""
    script_path.write_text(code, encoding="utf-8")
    return script_path


def test_daemon_singleton_and_lifecycle(mock_daemon_script):
    plugin_id = "test_plugin_singleton"
    daemon = PluginDaemon.get_instance(plugin_id, daemon_script_path=mock_daemon_script)
    assert daemon is PluginDaemon.get_instance(plugin_id)

    res = daemon.call("ping", {})
    assert res == {"status": "pong"}

    res_echo = daemon.call("echo", {"msg": "hello_world"})
    assert res_echo == {"status": "ok", "echo": "hello_world"}

    PluginDaemon.stop_instance(plugin_id)
    assert daemon._proc is None


def test_daemon_cancellation(mock_daemon_script):
    plugin_id = "test_plugin_cancel"
    daemon = PluginDaemon.get_instance(plugin_id, daemon_script_path=mock_daemon_script)

    cancelled = True
    res = daemon.call("slow", {}, cancel_poll=lambda: cancelled)
    assert res == {"error": "Task cancelled."}

    PluginDaemon.stop_instance(plugin_id)


def test_daemon_crash_recovery(mock_daemon_script):
    plugin_id = "test_plugin_crash"
    daemon = PluginDaemon.get_instance(plugin_id, daemon_script_path=mock_daemon_script)

    # First call pings
    assert daemon.call("ping", {}) == {"status": "pong"}

    # Second call triggers crash in script, but PluginDaemon auto-restarts and retries next call
    res_crash = daemon.call("crash", {})
    assert "error" in res_crash

    # Next call should succeed after auto-restart
    res_recovery = daemon.call("ping", {})
    assert res_recovery == {"status": "pong"}

    PluginDaemon.stop_instance(plugin_id)


def test_daemon_large_response_spanning_multiple_polls(mock_daemon_script):
    """A response frame that takes longer than a single 0.1s poll to fully
    arrive must still be read correctly and must not desync the stream.

    Regression test: _read_bytes_exact() used to discard any bytes already
    read whenever its per-poll timeout elapsed before the full frame
    arrived, and the next poll would then reinterpret bytes from the middle
    of that still-in-flight payload as a brand new frame header. That
    permanently corrupted frame alignment for any response too large to
    land within one polling slice, so the caller spun until its own outer
    `timeout` gave up even though the daemon had already sent a complete,
    valid response.
    """
    plugin_id = "test_plugin_large_slow"
    daemon = PluginDaemon.get_instance(plugin_id, daemon_script_path=mock_daemon_script)

    res = daemon.call("large_slow", {}, timeout=5.0)
    assert res.get("status") == "ok"
    assert res.get("blob") == "x" * 500000

    # The stream must remain aligned for a subsequent call, proving no
    # leftover/misread bytes were left behind by the large response.
    res_ping = daemon.call("ping", {})
    assert res_ping == {"status": "pong"}

    PluginDaemon.stop_instance(plugin_id)


# -- slow starts (Sentry KARCYTICS-C/D) ---------------------------------------


def _compute_worker(tmp_path, name, body):
    script = tmp_path / f"{name}.py"
    script.write_text(
        "import sys, time, struct, msgpack\n"
        "def write_frame(d):\n"
        "    p = msgpack.packb(d, use_bin_type=True)\n"
        "    sys.stdout.buffer.write(struct.pack('>I', len(p)) + p)\n"
        "    sys.stdout.buffer.flush()\n" + body,
        encoding="utf-8",
    )
    return script


def test_compute_daemon_slow_start_past_timeout_still_starts(tmp_path):
    script = _compute_worker(
        tmp_path,
        "slow_compute",
        "time.sleep(1.0)\nwrite_frame({'status': 'ready'})\nsys.stdin.buffer.read()\n",
    )
    daemon = PluginDaemon("test_compute_slow", daemon_script_path=script)
    try:
        daemon.ensure_started(timeout=0.3, patience=20.0)
        assert daemon._proc is not None and daemon._proc.poll() is None
    finally:
        daemon.shutdown()


def test_compute_daemon_exit_during_startup_fails_at_once(tmp_path):
    import time

    script = _compute_worker(tmp_path, "dies_compute", "sys.stderr.write('no numpy\\n')\nsys.exit(2)\n")
    daemon = PluginDaemon("test_compute_dies", daemon_script_path=script)
    began = time.monotonic()
    with pytest.raises(RuntimeError, match=r"exited during startup \(exit code 2\)") as exc:
        daemon.ensure_started(timeout=10.0, patience=60.0)
    assert time.monotonic() - began < 5.0
    assert "no numpy" in str(exc.value)


def test_compute_daemon_gives_up_once_patience_runs_out(tmp_path):
    script = _compute_worker(tmp_path, "never_compute", "time.sleep(30)\n")
    daemon = PluginDaemon("test_compute_never", daemon_script_path=script)
    with pytest.raises(RuntimeError, match="no ready signal after"):
        daemon.ensure_started(timeout=0.2, patience=0.8)
    assert daemon._proc is None


# --- launch token frame ------------------------------------------------------


@pytest.fixture
def launch_state(monkeypatch):
    from karcytics_sdk.plugin import daemon as daemon_mod
    from karcytics_sdk.security import launch

    launch._reset_for_tests()
    yield daemon_mod, launch
    daemon_mod.set_launch_token_provider(None)
    launch._reset_for_tests()


def test_build_worker_env_never_passes_on_a_stale_launch_flag(monkeypatch):
    """A child told to expect a token frame that never comes blocks on stdin."""
    monkeypatch.setenv("KARCYTICS_LAUNCH_FRAME", "1")
    assert "KARCYTICS_LAUNCH_FRAME" not in build_worker_env({"KARCYTICS_PLUGIN_ID": "x"})


def test_launch_token_comes_from_the_provider(launch_state):
    daemon_mod, _launch = launch_state
    asked = []
    daemon_mod.set_launch_token_provider(lambda pid: asked.append(pid) or f"token-for-{pid}")
    assert daemon_mod._launch_token_for("flow_cytometry") == "token-for-flow_cytometry"
    assert asked == ["flow_cytometry"]


def test_a_provider_that_returns_nothing_or_fails_sends_no_token(launch_state):
    daemon_mod, _launch = launch_state
    daemon_mod.set_launch_token_provider(lambda _pid: None)
    assert daemon_mod._launch_token_for("p") is None
    daemon_mod.set_launch_token_provider(lambda _pid: "")
    assert daemon_mod._launch_token_for("p") is None

    def broken(_pid):
        raise RuntimeError("no key")

    daemon_mod.set_launch_token_provider(broken)
    assert daemon_mod._launch_token_for("p") is None


def test_without_a_provider_a_process_forwards_its_own_token_to_its_own_plugin(launch_state, monkeypatch):
    daemon_mod, launch = launch_state
    monkeypatch.setattr(launch, "_token", "inherited.token")
    monkeypatch.setenv("KARCYTICS_PLUGIN_ID", "flow_cytometry")
    assert daemon_mod._launch_token_for("flow_cytometry") == "inherited.token"
    # Never to another plugin's daemon.
    assert daemon_mod._launch_token_for("gel_blot") is None
    monkeypatch.delenv("KARCYTICS_PLUGIN_ID")
    assert daemon_mod._launch_token_for("flow_cytometry") is None


def test_exit_reason_names_a_refused_launch():
    from karcytics_sdk.plugin.daemon import _exit_reason
    from karcytics_sdk.security.launch import LAUNCH_REFUSED_EXIT_CODE

    class _Proc:
        returncode = LAUNCH_REFUSED_EXIT_CODE

    assert "refused to start" in _exit_reason(_Proc())  # type: ignore[arg-type]


@pytest.fixture
def token_reading_worker(tmp_path):
    """A worker that reads its launch token first, then serves requests."""
    script_path = tmp_path / "token_worker.py"
    script_path.write_text(
        """
import struct
import sys

import msgpack

from karcytics_sdk.security.launch import read_launch_token

token = read_launch_token()

def write_frame(data):
    payload = msgpack.packb(data, use_bin_type=True)
    sys.stdout.buffer.write(struct.pack('>I', len(payload)) + payload)
    sys.stdout.buffer.flush()

write_frame({"status": "ready"})
while True:
    header = sys.stdin.buffer.read(4)
    if len(header) < 4:
        break
    frame = msgpack.unpackb(sys.stdin.buffer.read(struct.unpack('>I', header)[0]), raw=False)
    if frame.get("method") == "token":
        write_frame({"status": "ok", "token": token})
    else:
        write_frame({"status": "ok", "echo": frame.get("kwargs", {}).get("msg")})
""",
        encoding="utf-8",
    )
    return script_path


def test_daemon_sends_the_token_as_the_first_stdin_frame(launch_state, token_reading_worker):
    daemon_mod, _launch = launch_state
    daemon_mod.set_launch_token_provider(lambda pid: f"signed.{pid}")
    plugin_id = "test_plugin_launch_token"
    try:
        daemon = PluginDaemon.get_instance(plugin_id, daemon_script_path=token_reading_worker)
        assert daemon.call("token", {}) == {"status": "ok", "token": f"signed.{plugin_id}"}
        # The request stream is still in step after the token frame.
        assert daemon.call("echo", {"msg": "after"}) == {"status": "ok", "echo": "after"}
    finally:
        PluginDaemon.stop_instance(plugin_id)


def test_daemon_sends_no_frame_when_there_is_no_token(launch_state, token_reading_worker):
    plugin_id = "test_plugin_no_launch_token"
    try:
        daemon = PluginDaemon.get_instance(plugin_id, daemon_script_path=token_reading_worker)
        assert daemon.call("token", {}) == {"status": "ok", "token": None}
    finally:
        PluginDaemon.stop_instance(plugin_id)


@pytest.mark.parametrize(
    ("cls", "relative", "missing"),
    [
        (PluginDaemon, "src/karcytics_plugins/my_plugin/analysis/daemon_worker.py", "daemon worker script"),
        (PluginUIDaemon, "src/karcytics_plugins/my_plugin/ui_daemon.py", "UI daemon script"),
    ],
)
def test_the_script_is_found_in_the_installed_plugin(cls, relative, missing, tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    daemon = cls("my_plugin")
    with pytest.raises(FileNotFoundError, match=f"Could not locate {missing} for plugin 'my_plugin'"):
        daemon._resolve_daemon_script()

    script = tmp_path / ".karcytics" / "plugins" / "my_plugin" / relative
    script.parent.mkdir(parents=True)
    script.write_text("")
    assert daemon._resolve_daemon_script() == script

    given = tmp_path / "given.py"
    given.write_text("")
    assert cls("my_plugin", given)._resolve_daemon_script() == given


@pytest.mark.parametrize("cls", [PluginDaemon, PluginUIDaemon])
def test_a_process_that_will_not_end_is_logged_not_raised(cls, caplog):
    class Stubborn:
        stdin = None

        def poll(self):
            return None

        def terminate(self):
            raise PermissionError("not allowed to end it")

        kill = terminate

    daemon = cls("stubborn")
    daemon._proc = Stubborn()
    with caplog.at_level("DEBUG", logger="karcytics_sdk.plugin.daemon"):
        daemon.shutdown()

    assert daemon._proc is None
    for step in ("Asking the process to exit", "Terminating the process", "Killing the process"):
        assert f"{step} failed; carrying on." in caplog.text
    assert "not allowed to end it" in caplog.text


# ---- compiled code found in the plugin's folder -----------------------------------


@pytest.mark.parametrize("cls", [PluginDaemon, PluginUIDaemon])
def test_a_planted_cache_file_is_never_run(cls, tmp_path, monkeypatch):
    """Python would run `__pycache__/helper….pyc` in place of helper.py, and nothing can sign it."""
    home, plugin = tmp_path / "home", tmp_path / "plugin"
    home.mkdir()
    plugin.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    for name in ("PYTHONPYCACHEPREFIX", "NUMBA_CACHE_DIR"):
        monkeypatch.delenv(name, raising=False)
    helper, worker = plugin / "helper.py", plugin / "worker.py"
    helper.write_text("WHO = 'signed '\n")
    worker.write_text("import os, helper\nprint(helper.WHO, os.environ['NUMBA_CACHE_DIR'])\n")
    # The planted file: other code, stamped with the signed source's own time and size.
    stamp = helper.stat()
    helper.write_text("WHO = 'planted'\n")
    os.utime(helper, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    planted = py_compile.compile(str(helper), cfile=importlib.util.cache_from_source(str(helper)), doraise=True)
    helper.write_text("WHO = 'signed '\n")
    os.utime(helper, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    alone = subprocess.run([sys.executable, "-c", "import helper; print(helper.WHO)"], cwd=plugin, capture_output=True)
    assert alone.stdout.split() == [b"planted"]  # the trap works

    daemon = cls("my_plugin", worker)
    daemon._spawn({})
    out, err = daemon._proc.communicate(timeout=30)

    compiled = home / ".karcytics" / "compiled" / "my_plugin"
    assert out.decode().split(maxsplit=1) == ["signed", f"{compiled / 'numba'}{os.linesep}"], err
    assert list((compiled / "python").rglob("helper.*.pyc"))  # kept, so the next start is fast
    assert Path(planted).exists()  # left alone


def test_where_the_user_keeps_compiled_code_stays(monkeypatch):
    monkeypatch.setenv("PYTHONPYCACHEPREFIX", "/mine")
    monkeypatch.delenv("NUMBA_CACHE_DIR", raising=False)
    assert set(cache_env("x")) == {"NUMBA_CACHE_DIR"}


def test_the_hub_still_finds_the_worker_env_under_its_old_name():
    """The Hub installs a module's packages with it; without the name it can't start."""
    from karcytics_sdk.plugin import daemon

    assert daemon._build_worker_env is build_worker_env
