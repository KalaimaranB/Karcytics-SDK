"""Trust Architecture Manager for Karcytics.

Handles cryptographic integrity verification for plugins using Ed25519
signatures and Split-Manifest architecture, including double-signing
consensus verification (Signing RBAC) and covert backdoor audits.
"""

import hashlib
import json
import logging
import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

from karcytics_sdk.plugin.manifest_parser import ManifestParser

if TYPE_CHECKING:
    from .trust_storage import TrustCache
from karcytics_sdk.plugin.security_parser import SecurityParser

from .trust_overrides import LocalTrustRegistry
from .trust_path import ED25519_KEY_BYTES, TrustChain, TrustLink

logger = logging.getLogger(__name__)

# Hardcoded Karcytics Authority Public Key (The Root of Trust)
_FALLBACK_ROOT_PUBLIC_KEY_HEX = "079c0fad50c5d408da83b1ee45c6e788fa540c062efa5c4b1af7f13ed030df26"
KARCYTICS_ROOT_PUBLIC_KEY_HEX = os.getenv("KARCYTICS_ROOT_PUBLIC_KEY_HEX", _FALLBACK_ROOT_PUBLIC_KEY_HEX)


@dataclass
class VerificationResult:
    """Result of a plugin trust verification check."""

    success: bool
    trust_level: str = "untrusted"
    error_message: str = ""
    trust_path: list[dict] | None = None
    developer_name: str | None = None
    developer_key: str | None = None
    calculated_hashes: dict | None = None


# A Windows folder link, which `islink` doesn't count as one (Python 3.12 and later can tell).
_is_junction: Callable[[str], bool] = getattr(os.path, "isjunction", lambda _path: False)


class _CheckFailed(Exception):
    """One of the signature checks failed; the text is what the user is told."""


# Never walked: development folders, full of files nobody signed.
_PRUNED_FOLDERS = {".venv", "venv", ".git", ".idea", ".vscode", ".pytest_cache", ".github"}
# What may not hide in a folder that is excluded from signing.
_SCRIPT_EXTENSIONS = (".py", ".pyw", ".qml", ".sh", ".exe", ".bat")
# Compiled Python. Python writes it to __pycache__, where nobody can sign it: a plugin's process
# never reads it from there (`worker_env.cache_env`). Anywhere else Python would import it.
_BYTECODE_EXTENSIONS = (".pyc", ".pyo")
_BYTECODE_FOLDER = "__pycache__"
_ANCHOR_ISSUERS = ("Karcytics Core Authority", "Karcytics Project Runner")


class TrustManager:
    """Manages the verification of plugin integrity and authorship."""

    # Common system noise and runtime output files that are implicitly ignored
    IGNORE_LIST = {
        ".DS_Store",
        "Thumbs.db",
        "__pycache__",
        ".git",
        ".github",
        ".vscode",
        ".idea",
        ".pytest_cache",
        ".venv",
        "venv",
        "cache",
        "results",
        "temp",
        "logs",
        "output",
        "dist",
        "build",
        "signature.bin",
        "project_signature.bin",
        "trust_chain.json",
        "pyproject.toml",
        "security.json",
        "dev_cert.bin",
    }

    # Files that MUST be signed and are never ignored in standard zones.
    # .so/.pyd (compiled Python extensions) and .dylib/.dll (native shared libraries) are here so
    # a semi-compiled plugin's shipped logic is verified exactly like .py source. This set is NOT
    # the same as the "covert backdoor" audit's executable set below: that audit must never flag a
    # plugin's own .venv, which is full of unsigned .so by design.
    MANDATORY_EXTENSIONS = {
        ".py",
        ".pyw",
        ".pyc",
        ".pyo",
        ".qml",
        ".json",
        ".yml",
        ".yaml",
        ".fcs",
        ".png",
        ".jpg",
        ".so",
        ".pyd",
        ".dylib",
        ".dll",
    }

    def __init__(self, root_public_key: ed25519.Ed25519PublicKey | None = None):
        """Initialize the manager with a Root Public Key and local overrides."""
        self.primary_root = root_public_key
        self.trusted_roots: list[ed25519.Ed25519PublicKey] = []
        self._load_all_roots()

        self.overrides = LocalTrustRegistry()
        self._cache: TrustCache | None = None

    def _load_all_roots(self) -> None:
        """Load all trusted root keys including those in ~/.karcytics/trusted_roots/."""
        self.trusted_roots = []
        if self.primary_root:
            self.trusted_roots.append(self.primary_root)
        else:
            try:
                hardcoded_root = ed25519.Ed25519PublicKey.from_public_bytes(
                    bytes.fromhex(KARCYTICS_ROOT_PUBLIC_KEY_HEX)
                )
                self.trusted_roots.append(hardcoded_root)
            except Exception as e:
                logger.error(f"Failed to load hardcoded root key: {e}")

        roots_dir = Path.home() / ".karcytics" / "trusted_roots"
        roots_dir.mkdir(parents=True, exist_ok=True)

        for key_file in roots_dir.glob("*.pub"):
            try:
                with open(key_file, "rb") as f:
                    key_data = f.read()
                    if b"BEGIN PUBLIC KEY" in key_data:
                        pub_key = serialization.load_pem_public_key(key_data)
                    else:
                        pub_key = ed25519.Ed25519PublicKey.from_public_bytes(key_data)

                    if isinstance(pub_key, ed25519.Ed25519PublicKey):
                        self.trusted_roots.append(pub_key)
            except Exception as e:
                logger.error(f"Failed to load trusted anchor {key_file.name}: {e}")

    def trust_developer(self, developer_name: str, public_key_hex: str) -> bool:
        """Manually accepts a developer as a personal trust anchor."""
        try:
            pub_bytes = bytes.fromhex(public_key_hex)
            if len(pub_bytes) != ED25519_KEY_BYTES:
                return False

            roots_dir = Path.home() / ".karcytics" / "trusted_roots"
            roots_dir.mkdir(parents=True, exist_ok=True)

            safe_name = developer_name.lower().replace(" ", "_")
            key_path = roots_dir / f"manual_{safe_name}.pub"

            with open(key_path, "wb") as f:
                f.write(pub_bytes)

            self._load_all_roots()
            logger.info(f"Personally accepted trust for developer: {developer_name}")

            if self._cache:
                self._cache.data.clear()
                self._cache._save()

            return True
        except Exception as e:
            logger.error(f"Failed to manually trust developer {developer_name}: {e}")
            return False

    def _get_cache(self) -> "TrustCache | None":
        """The verification record, for the Hub (`trust_module`). Verifying doesn't use it."""
        if self._cache is None:
            try:
                from .trust_storage import TrustCache

                self._cache = TrustCache()
            except ImportError:
                self._cache = None
        return self._cache

    def verify_plugin(self, plugin_path: Path) -> VerificationResult:
        """Check a plugin folder's signatures and the hash of every file in it.

        Always in full: an earlier result, or unchanged file times, prove nothing
        about what is in the folder now. (The "verified_cache" level is from older
        SDKs, which did skip the check; nothing returns it any more.)
        """
        logger.debug("Verifying plugin %s", plugin_path.name)
        integrity_result: VerificationResult | None = None
        try:
            # 1. Authenticity: Double-Signing & RBAC Checks
            auth_result = self._verify_signatures(plugin_path)

            # 2. Integrity & Covert Backdoor Auditing
            integrity_result = self._check_integrity(plugin_path)

            if not auth_result.success or not integrity_result.success:
                hashes = integrity_result.calculated_hashes or {}
                if self.overrides.is_locally_trusted(plugin_path.name, hashes):
                    return VerificationResult(
                        success=True,
                        trust_level="verified_local",
                        trust_path=[
                            {"name": "Local System User", "status": "root", "key": "Manual Override"},
                            {"name": "Security Check Bypassed", "status": "anchor", "key": "Local Machine Policy"},
                        ],
                    )

                final_res = auth_result if not auth_result.success else integrity_result
                final_res.calculated_hashes = hashes

                logger.warning("Plugin %s is not trusted: %s", plugin_path.name, final_res.error_message)
                return final_res

            return VerificationResult(
                success=True,
                trust_level="verified_developer",
                calculated_hashes=integrity_result.calculated_hashes,
                trust_path=auth_result.trust_path,
            )

        except Exception as e:
            logger.exception(f"Verification failed critically for {plugin_path.name}")
            return VerificationResult(
                success=False,
                error_message=f"Critical Verification Error: {str(e)}",
                calculated_hashes=integrity_result.calculated_hashes if integrity_result else None,
            )

    # ---- who signed it -------------------------------------------------------

    def _verify_signatures(self, plugin_path: Path) -> VerificationResult:
        """Verifies multi-level trust chains, double-signing, and Signing RBAC."""
        try:
            self._require_signing_files(plugin_path)
            manifest, ledger = self._read_bound_manifest(plugin_path)
            names, path = self._trusted_keys(self._read_chain(plugin_path))
            signed_bytes = json.dumps(ledger, sort_keys=True, separators=(",", ":")).encode("utf-8")

            if not self._signed_by_any(names, (plugin_path / "signature.bin").read_bytes(), signed_bytes):
                raise _CheckFailed("Invalid Plugin Signature (No trusted developer key could verify it).")
            self._require_co_signers(manifest, set(names.values()))
            project_sig_file = plugin_path / "project_signature.bin"  # from the project's CI, if it has one
            if project_sig_file.exists() and not self._signed_by_any(
                names, project_sig_file.read_bytes(), signed_bytes
            ):
                raise _CheckFailed("Invalid Project CI Co-Signature (Project check failed).")
        except _CheckFailed as e:
            return VerificationResult(success=False, error_message=str(e))
        except Exception as e:
            return VerificationResult(success=False, error_message=f"Chain Verification Error: {str(e)}")
        return VerificationResult(success=True, trust_path=[{"name": "Karcytics Core", "status": "root"}, *path])

    @staticmethod
    def _require_signing_files(plugin_path: Path) -> None:
        if not (plugin_path / "trust_chain.json").exists():
            raise _CheckFailed("Security Error: trust_chain.json missing. Plugin is untrusted.")
        if not (plugin_path / "signature.bin").exists() or not (plugin_path / "security.json").exists():
            raise _CheckFailed("Security Error: signature.bin or security.json missing.")

    @staticmethod
    def _read_bound_manifest(plugin_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
        """The manifest and the ledger, once the ledger is shown to be about this manifest and folder."""
        manifest_file = plugin_path / "pyproject.toml"
        manifest = ManifestParser().parse_file(manifest_file)
        parser = SecurityParser()
        ledger = parser.parse_file(str(plugin_path / "security.json"))
        parser.verify_manifest_binding(manifest_file, ledger)
        if manifest.get("id") != plugin_path.name:
            raise _CheckFailed("Identity Mismatch: Plugin ID does not match folder name.")
        return manifest, ledger

    @staticmethod
    def _read_chain(plugin_path: Path) -> list[TrustLink]:
        chain = TrustChain.from_file(plugin_path / "trust_chain.json")
        if not chain or not chain.links:
            raise _CheckFailed("Invalid or empty trust chain.")
        return chain.links

    def _trusted_keys(self, links: list[TrustLink]) -> tuple[dict[str, str], list[dict[str, str]]]:
        """The keys in the chain that lead to a trusted root.

        Returns each one's owner by public key (hex), and the steps from the
        root's side to show the user. Goes over the links until a pass adds
        nothing, because a link may come before the one it depends on.
        """
        names: dict[str, str] = {}
        path: list[dict[str, str]] = []
        waiting = list(links)
        progress = True
        while progress:
            progress = False
            for link in waiting[:]:
                if not self._vouched_for(link, names):
                    continue
                names[link.subject_pub] = link.subject_name
                status = "anchor" if link.issuer_name in _ANCHOR_ISSUERS else "verified"
                path.append({"name": link.subject_name, "status": status, "key": link.subject_pub})
                waiting.remove(link)
                progress = True
        return names, path[::-1]

    def _vouched_for(self, link: TrustLink, names: dict[str, str]) -> bool:
        """Whether a trusted root, or the already trusted issuer the link names, signed its key."""
        subject = bytes.fromhex(link.subject_pub)
        signature = bytes.fromhex(link.signature)
        for root in self.trusted_roots:
            try:
                root.verify(signature, subject)
                return True
            except Exception:
                continue
        issuers = {pub: name for pub, name in names.items() if name == link.issuer_name}
        return self._signed_by_any(issuers, signature, subject)

    @staticmethod
    def _signed_by_any(names: dict[str, str], signature: bytes, content: bytes) -> bool:
        """Whether one of these keys (hex) made `signature` over `content`."""
        for pub_hex in names:
            try:
                ed25519.Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex)).verify(signature, content)
                return True
            except InvalidSignature:
                continue
        return False

    @staticmethod
    def _require_co_signers(manifest: dict[str, Any], trusted_names: set[str]) -> None:
        """Every author allowed to sign code has to be in the chain of trust."""
        required = [a["name"] for a in manifest.get("authors", []) if "sign_code" in a.get("permissions", [])]
        for name in required:
            if name not in trusted_names:
                raise _CheckFailed(f"Co-Author Untrusted: Required co-signer '{name}' has not signed or is untrusted.")

    # ---- what is in the folder -----------------------------------------------

    def _check_integrity(self, plugin_path: Path) -> VerificationResult:
        """Verifies every file against the signed security hashes and performs covert backdoor audits."""
        try:
            security_file = plugin_path / "security.json"
            if not security_file.exists():
                return VerificationResult(success=False, error_message="Missing security.json ledger.")
            ledger = SecurityParser().parse_file(str(security_file))
            signed: dict[str, str] = ledger.get("hashes", {})
            # Includes the signing files themselves (IGNORE_LIST), which can't hold their own hash.
            ignored = self.IGNORE_LIST | {e.rstrip("/") for e in ledger.get("exclusions", [])}

            found: dict[str, str] = {}
            problems: list[str] = []
            for rel_path in self._files_in(plugin_path):
                if rel_path.endswith("/"):
                    found[rel_path] = f"link to {os.path.realpath(plugin_path / rel_path)}"
                    problems.append(f"Linked Folder: {rel_path} leads to files that can't be checked.")
                    continue
                if not ignored.isdisjoint(rel_path.split("/")):
                    if self._is_hidden_code(rel_path):  # stop at once: nothing else matters now
                        # Recorded, so that trusting this state by hand is trusting this file too.
                        found[rel_path] = self._hash_file(os.path.join(plugin_path, rel_path))
                        return VerificationResult(
                            success=False,
                            error_message=f"Unauthorized Executable in Excluded Directory: Found '{rel_path}' inside an ignored zone.",
                            calculated_hashes=found,
                        )
                    continue
                found[rel_path] = self._hash_file(os.path.join(plugin_path, rel_path))
                problems += self._file_problems(rel_path, found[rel_path], signed)
            problems += [
                f"Missing File: {path} was signed but is not present on disk." for path in signed if path not in found
            ]
            return VerificationResult(
                success=not problems,
                trust_level="untrusted" if problems else "verified_developer",
                error_message=problems[0] if problems else "",
                calculated_hashes=found,
            )
        except Exception as e:
            return VerificationResult(success=False, error_message=f"Integrity Check Error: {str(e)}")

    @staticmethod
    def _is_hidden_code(rel_path: str) -> bool:
        """Whether a file in a folder that isn't signed is code, other than Python's own cache."""
        if rel_path.endswith(_BYTECODE_EXTENSIONS):
            return _BYTECODE_FOLDER not in rel_path.split("/")[-2:-1]
        return rel_path.endswith(_SCRIPT_EXTENSIONS)

    @staticmethod
    def _files_in(plugin_path: Path) -> Iterator[str]:
        """Every file in the plugin outside development folders, as the ledger writes paths.

        A folder that is a link ends in "/": its files are somewhere else, so they aren't listed.

        Ledger keys always use "/" (sign_plugin writes them that way). On
        Windows os.path.relpath returns backslashes, so convert before
        comparing, or every file looks unsigned there.
        """
        for root, dirs, files in os.walk(plugin_path):
            dirs[:] = [d for d in dirs if d not in _PRUNED_FOLDERS]
            for folder in dirs:
                path = os.path.join(root, folder)
                if os.path.islink(path) or _is_junction(path):
                    yield os.path.relpath(path, plugin_path).replace(os.sep, "/") + "/"
            for file in files:
                yield os.path.relpath(os.path.join(root, file), plugin_path).replace(os.sep, "/")

    def _file_problems(self, rel_path: str, calculated: str, signed: dict[str, str]) -> list[str]:
        """What is wrong with one file: unsigned though it can carry code or data, or changed since."""
        if rel_path not in signed:
            if rel_path.endswith(tuple(self.MANDATORY_EXTENSIONS)):
                return [f"Unauthorized File: {rel_path} is not in the signed security hashes."]
            return []
        if calculated != signed[rel_path]:
            return [f"Integrity Mismatch: {rel_path} has been tampered with."]
        return []

    def _hash_file(self, full_path: str) -> str:
        """Utility to calculate SHA-256 for a file."""
        hasher = hashlib.sha256()
        path_obj = Path(full_path)

        # Normalize line endings for text files to prevent cross-platform signature mismatches
        text_extensions = {".py", ".pyw", ".qml", ".json", ".yml", ".yaml", ".toml", ".md", ".txt"}
        if path_obj.suffix.lower() in text_extensions:
            try:
                text = path_obj.read_text(encoding="utf-8")
                hasher.update(text.replace("\r\n", "\n").encode("utf-8"))
                return hasher.hexdigest()
            except UnicodeDecodeError:
                pass

        with open(full_path, "rb") as f:
            for chunk in iter(lambda: f.read(4096), b""):
                hasher.update(chunk)
        return hasher.hexdigest()
