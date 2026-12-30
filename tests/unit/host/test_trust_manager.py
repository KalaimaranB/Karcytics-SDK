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


# ---- who signed it: every way that check fails -----------------------------------


def _refused(plugin: SignedPlugin) -> str:
    """The reason the plugin is refused, which is also what the signature check alone says."""
    manager = plugin.manager()
    result = manager.verify_plugin(plugin.path)
    assert not result.success and result.trust_level == "untrusted"
    assert result.trust_path is None
    assert manager._verify_signatures(plugin.path).error_message == result.error_message
    return result.error_message


@pytest.mark.parametrize(
    ("file", "message"),
    [
        ("trust_chain.json", "Security Error: trust_chain.json missing. Plugin is untrusted."),
        ("signature.bin", "Security Error: signature.bin or security.json missing."),
        ("security.json", "Security Error: signature.bin or security.json missing."),
    ],
)
def test_a_missing_signing_file(plugin, file, message):
    (plugin.path / file).unlink()
    assert _refused(plugin) == message


def test_a_plugin_in_another_ones_folder(plugin):
    plugin.sign(plugin_id="other_plugin")
    assert _refused(plugin) == "Identity Mismatch: Plugin ID does not match folder name."


def test_a_manifest_changed_after_signing(plugin):
    with open(plugin.path / "pyproject.toml", "a") as f:
        f.write("# changed\n")
    message = _refused(plugin)
    assert message.startswith("Chain Verification Error: Cryptographic bind mismatch: pyproject.toml SHA-256")


@pytest.mark.parametrize("content", ["[]", "not json", '[{"subject_name": "x"}]'])
def test_an_empty_or_unreadable_chain(plugin, content):
    plugin.write("trust_chain.json", content)
    assert _refused(plugin) == "Invalid or empty trust chain."


def test_a_link_that_is_not_hex(plugin):
    plugin.links[0]["signature"] = "zz"
    plugin.sign()
    assert _refused(plugin).startswith("Chain Verification Error: non-hexadecimal number found")


NO_DEVELOPER = "Invalid Plugin Signature (No trusted developer key could verify it)."


def test_a_developer_nobody_vouches_for(plugin):
    plugin.links = [plugin.link("Developer", plugin.developer, "Root", signed_by=Key.generate())]
    plugin.sign()
    assert _refused(plugin) == NO_DEVELOPER


def test_a_ledger_signed_by_someone_else(plugin):
    ledger = json.loads((plugin.path / "security.json").read_text())
    (plugin.path / "signature.bin").write_bytes(plugin.signature(Key.generate(), ledger))
    assert _refused(plugin) == NO_DEVELOPER


def test_a_ledger_edited_to_match_an_edited_file(plugin):
    edited = plugin.write("main.py", "tampered")
    ledger = json.loads((plugin.path / "security.json").read_text())
    ledger["hashes"]["main.py"] = hashlib.sha256(edited.read_bytes()).hexdigest()
    plugin.write("security.json", json.dumps(ledger))
    assert _refused(plugin) == NO_DEVELOPER


def test_a_required_co_signer_who_is_not_in_the_chain(plugin):
    plugin.sign(signers=("Developer", "Second"))
    assert _refused(plugin) == "Co-Author Untrusted: Required co-signer 'Second' has not signed or is untrusted."


def test_a_chain_through_another_developer_in_any_order(plugin):
    lead = Key.generate()
    plugin.links = [
        plugin.link("Developer", plugin.developer, "Lead", lead),  # its parent comes later in the file
        plugin.link("Lead", lead, "Karcytics Core Authority", plugin.root),
    ]
    plugin.sign(signers=("Developer", "Lead"))
    result = plugin.manager().verify_plugin(plugin.path)
    assert result.success, result.error_message
    assert [(step["name"], step["status"]) for step in result.trust_path] == [
        ("Karcytics Core", "root"),
        ("Developer", "verified"),
        ("Lead", "anchor"),
    ]


def test_a_link_that_names_a_parent_which_did_not_sign_it(plugin):
    plugin.links = [
        plugin.link("Lead", Key.generate(), "Root", plugin.root),
        plugin.link("Developer", plugin.developer, "Lead", signed_by=Key.generate()),
    ]
    plugin.sign()
    assert _refused(plugin) == NO_DEVELOPER


def test_the_project_co_signature(plugin):
    runner = Key.generate()
    plugin.links.append(plugin.link("Runner", runner, "Karcytics Project Runner", plugin.root))
    plugin.sign()
    ledger = json.loads((plugin.path / "security.json").read_text())

    (plugin.path / "project_signature.bin").write_bytes(plugin.signature(runner, ledger))
    assert plugin.manager().verify_plugin(plugin.path).success

    (plugin.path / "project_signature.bin").write_bytes(plugin.signature(Key.generate(), ledger))
    assert _refused(plugin) == "Invalid Project CI Co-Signature (Project check failed)."


# ---- what is in the folder: every way that check fails ---------------------------


def test_integrity_without_a_ledger(plugin):
    (plugin.path / "security.json").unlink()
    result = plugin.manager()._check_integrity(plugin.path)
    assert not result.success and result.error_message == "Missing security.json ledger."


def test_integrity_with_an_unreadable_ledger(plugin):
    plugin.write("security.json", "{")
    result = plugin.manager()._check_integrity(plugin.path)
    assert not result.success
    assert result.error_message.startswith("Integrity Check Error: Invalid JSON format:")


def test_a_signed_file_that_is_gone(plugin):
    (plugin.path / "main.py").unlink()
    result = plugin.manager().verify_plugin(plugin.path)
    assert result.error_message == "Missing File: main.py was signed but is not present on disk."
    assert set(result.calculated_hashes) == {"pkg/helper.py"}


@pytest.mark.parametrize("folder", ["cache", "logs", "private"])
def test_a_script_in_a_folder_that_is_not_signed(plugin, folder):
    plugin.sign(exclusions=["private/"])
    plugin.write(f"{folder}/notes.txt", "results are fine here")
    assert plugin.manager().verify_plugin(plugin.path).success

    plugin.write(f"{folder}/run.sh", "echo hello")
    result = plugin.manager().verify_plugin(plugin.path)
    assert not result.success
    assert result.error_message == (
        f"Unauthorized Executable in Excluded Directory: Found '{folder}/run.sh' inside an ignored zone."
    )


def test_an_unsigned_file_matters_only_if_it_can_carry_code_or_data(plugin):
    plugin.write("README.txt", "hello")
    plugin.write("pkg/__pycache__/helper.txt", "not looked at")
    result = plugin.manager().verify_plugin(plugin.path)
    assert result.success, result.error_message
    assert set(result.calculated_hashes) == {"main.py", "pkg/helper.py", "README.txt"}

    plugin.write("native.so", "binary")
    result = plugin.manager().verify_plugin(plugin.path)
    assert result.error_message == "Unauthorized File: native.so is not in the signed security hashes."


def test_the_first_problem_found_is_the_one_reported(plugin):
    plugin.write("main.py", "tampered")
    (plugin.path / "pkg" / "helper.py").unlink()
    result = plugin.manager()._check_integrity(plugin.path)
    assert result.error_message == "Integrity Mismatch: main.py has been tampered with."
    assert result.trust_level == "untrusted"
    assert result.calculated_hashes == {"main.py": hashlib.sha256(b"tampered").hexdigest()}


@pytest.mark.parametrize("name", ["helper.pyc", "pkg/helper.pyo"])
def test_compiled_python_beside_the_source_must_be_signed(plugin, name):
    plugin.write(name, "planted")
    result = plugin.manager().verify_plugin(plugin.path)
    assert result.error_message == f"Unauthorized File: {name} is not in the signed security hashes."


def test_pythons_own_cache_is_allowed_but_not_a_script_in_it(plugin):
    plugin.write("pkg/__pycache__/helper.cpython-312.pyc", "what python writes")
    assert plugin.manager().verify_plugin(plugin.path).success

    plugin.write("pkg/__pycache__/run.py", "print('hello')")
    message = plugin.manager().verify_plugin(plugin.path).error_message
    assert message.startswith("Unauthorized Executable in Excluded Directory: Found 'pkg/__pycache__/run.py'")


def test_compiled_python_hidden_in_a_folder_that_is_not_signed(plugin):
    plugin.write("cache/helper.pyc", "planted")
    assert "Found 'cache/helper.pyc'" in plugin.manager().verify_plugin(plugin.path).error_message


@pytest.mark.skipif(os.name == "nt", reason="making a link needs a privilege on Windows")
@pytest.mark.parametrize("name", ["pkg/more", "cache"])
def test_a_folder_that_is_a_link_is_refused(plugin, tmp_path, name):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "code.py").write_text("print('hello')")
    (plugin.path / name).symlink_to(outside, target_is_directory=True)
    result = plugin.manager().verify_plugin(plugin.path)
    assert result.error_message == f"Linked Folder: {name}/ leads to files that can't be checked."

    manager = plugin.manager()
    manager.overrides.trust_current_state("my_plugin", result.calculated_hashes)
    assert manager.verify_plugin(plugin.path).success
    (plugin.path / name).unlink()
    (plugin.path / name).symlink_to(tmp_path, target_is_directory=True)
    assert not manager.verify_plugin(plugin.path).success


@pytest.mark.skipif(os.name == "nt", reason="making a link needs a privilege on Windows")
def test_a_plugin_folder_that_is_itself_a_link_passes(plugin, tmp_path):
    linked = tmp_path / "plugins"
    linked.mkdir()
    (linked / "my_plugin").symlink_to(plugin.path, target_is_directory=True)
    assert plugin.manager().verify_plugin(linked / "my_plugin").success


# ---- the two together ------------------------------------------------------------


def test_the_signature_problem_is_reported_before_the_files(plugin):
    plugin.write("main.py", "tampered")
    (plugin.path / "trust_chain.json").unlink()
    result = plugin.manager().verify_plugin(plugin.path)
    assert result.error_message == "Security Error: trust_chain.json missing. Plugin is untrusted."
    assert set(result.calculated_hashes) == {"main.py", "pkg/helper.py"}  # what "trust anyway" records


def test_a_state_the_user_trusted_passes_until_it_changes(plugin):
    plugin.write("main.py", "my own edit")
    manager = plugin.manager()
    manager.overrides.trust_current_state("my_plugin", manager.verify_plugin(plugin.path).calculated_hashes)
    result = manager.verify_plugin(plugin.path)
    assert result.success and result.trust_level == "verified_local"

    plugin.write("main.py", "another edit")
    assert not manager.verify_plugin(plugin.path).success


def test_a_script_added_to_a_trusted_state_ends_the_trust(plugin):
    plugin.write("main.py", "my own edit")
    manager = plugin.manager()
    manager.overrides.trust_current_state("my_plugin", manager.verify_plugin(plugin.path).calculated_hashes)
    plugin.write("zzz/cache/run.py", "print('hello')")  # often the last file looked at
    assert not manager.verify_plugin(plugin.path).success


def test_an_unexpected_failure_is_a_refusal(plugin, monkeypatch):
    manager = plugin.manager()
    monkeypatch.setattr(manager, "_verify_signatures", lambda _path: 1 / 0)
    result = manager.verify_plugin(plugin.path)
    assert not result.success
    assert result.error_message == "Critical Verification Error: division by zero"
