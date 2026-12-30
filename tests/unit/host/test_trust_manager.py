"""Plugin verification: a signed plugin passes, and any change to it since is found."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519

from karcytics_sdk.host.trust_manager import TrustManager
from karcytics_sdk.host.trust_storage import TrustCache

Key = ed25519.Ed25519PrivateKey


def _raw(key: Key) -> bytes:
    return key.public_key().public_bytes_raw()


@dataclass
class SignedPlugin:
    """A plugin folder signed by a developer whom `root` vouches for."""

    path: Path
    root: Key = field(default_factory=Key.generate)
    developer: Key = field(default_factory=Key.generate)
    links: list[dict[str, str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.path.mkdir()
        self.write("main.py", "class MyPlugin: pass")
        self.write("pkg/helper.py", "VALUE = 1\n")
        self.links = [self.link("Developer", self.developer, "Root", self.root)]
        self.sign()

    @staticmethod
    def link(name: str, key: Key, issuer: str, signed_by: Key) -> dict[str, str]:
        return {
            "subject_name": name,
            "subject_pub": _raw(key).hex(),
            "issuer_name": issuer,
            "signature": signed_by.sign(_raw(key)).hex(),
        }

    def write(self, name: str, text: str) -> Path:
        file = self.path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, newline="\n")
        return file

    def sign(self, *, plugin_id: str | None = None, signers: tuple[str, ...] = ("Developer",), exclusions=()) -> None:
        """Write the manifest, the ledger of what is in the folder now, the chain and the signature."""
        authors = ", ".join(f'{{ name = "{n}", role = "Dev", permissions = ["sign_code"] }}' for n in signers)
        manifest = self.write(
            "pyproject.toml",
            '[project]\nname = "p"\nversion = "1.0.0"\ndescription = "d"\n'
            f'authors = [{{ name = "Developer" }}]\n\n[tool.karcytics.plugin]\nid = "{plugin_id or self.path.name}"\n'
            f"authors = [{authors}]\n",
        )
        hashes = {
            file.relative_to(self.path).as_posix(): hashlib.sha256(file.read_bytes()).hexdigest()
            for file in self.path.rglob("*.py")
        }
        self.sign_ledger(
            {
                "security_version": 1,
                "plugin_id": self.path.name,
                "manifest_hash": hashlib.sha256(manifest.read_bytes()).hexdigest(),
                "exclusions": list(exclusions),
                "hashes": hashes,
            }
        )
        self.write("trust_chain.json", json.dumps(self.links))

    def sign_ledger(self, ledger: dict) -> None:
        self.write("security.json", json.dumps(ledger))
        (self.path / "signature.bin").write_bytes(self.signature(self.developer, ledger))

    @staticmethod
    def signature(key: Key, ledger: dict) -> bytes:
        return key.sign(json.dumps(ledger, sort_keys=True, separators=(",", ":")).encode())

    def manager(self) -> TrustManager:
        return TrustManager(root_public_key=self.root.public_key())


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    return home


@pytest.fixture
def plugin(home, tmp_path) -> SignedPlugin:
    return SignedPlugin(tmp_path / "my_plugin")


# ---- every check is a full one ---------------------------------------------------


def test_an_untouched_plugin_passes_every_time(plugin):
    manager = plugin.manager()
    for _ in range(2):
        result = manager.verify_plugin(plugin.path)
        assert result.success, result.error_message
        assert result.trust_level == "verified_developer"
        assert [step["name"] for step in result.trust_path] == ["Karcytics Core", "Developer"]
        assert set(result.calculated_hashes) == {"main.py", "pkg/helper.py"}


def _times(folder: Path) -> dict[Path, tuple[int, int]]:
    return {p: (p.stat().st_atime_ns, p.stat().st_mtime_ns) for p in [folder, *folder.rglob("*")]}


def _restore(times: dict[Path, tuple[int, int]]) -> None:
    for path, stamp in times.items():
        os.utime(path, ns=stamp)


@pytest.mark.parametrize("same_manager", [True, False])
@pytest.mark.parametrize("recorded", [True, False])
def test_an_edit_is_found_after_its_time_is_put_back(plugin, same_manager, recorded):
    manager = plugin.manager()
    assert manager.verify_plugin(plugin.path).success
    if recorded:  # what an older SDK, sharing the same home, leaves behind
        TrustCache().mark_as_trusted(plugin.path)
    times = _times(plugin.path)

    (plugin.path / "pkg" / "helper.py").write_text("VALUE = 2\n")
    _restore(times)

    assert _times(plugin.path) == times
    if recorded:
        assert TrustCache().is_trusted(plugin.path)  # file times can't tell
    result = (manager if same_manager else plugin.manager()).verify_plugin(plugin.path)
    assert not result.success
    assert result.error_message == "Integrity Mismatch: pkg/helper.py has been tampered with."


def test_an_added_file_is_found_after_the_times_are_put_back(plugin):
    manager = plugin.manager()
    assert manager.verify_plugin(plugin.path).success
    times = _times(plugin.path)

    added = plugin.write("pkg/extra.py", "print('hello')")
    _restore({**times, added: times[plugin.path / "main.py"]})

    result = manager.verify_plugin(plugin.path)
    assert not result.success
    assert result.error_message == "Unauthorized File: pkg/extra.py is not in the signed security hashes."


# ---- what verification writes ----------------------------------------------------


def test_verifying_logs_through_logging_and_leaves_no_file(plugin, home, caplog):
    manager = plugin.manager()
    plugin.write("main.py", "tampered")
    with caplog.at_level(logging.DEBUG, logger="karcytics_sdk.host.trust_manager"):
        manager.verify_plugin(plugin.path)
    assert "my_plugin is not trusted: Integrity Mismatch: main.py" in caplog.text
    assert not (home / ".karcytics" / "trust_debug.log").exists()


def test_the_record_stays_usable_for_the_hub(plugin):
    cache = plugin.manager()._get_cache()
    cache.mark_as_trusted(plugin.path)
    del cache.data["my_plugin"]  # what the Hub's trust_module does
    cache._save()
    assert TrustCache().data == {}
