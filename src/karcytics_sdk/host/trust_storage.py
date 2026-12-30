"""A record of which plugins were verified, kept for the Hub and older SDKs.

It is not evidence of trust: it compares file modification times, and anyone
who can edit a file can also put its old time back. `TrustManager.verify_plugin`
neither reads nor writes it; a full signature and hash check takes under 0.1 s.
"""

import json
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class TrustCache:
    """Plugins recorded as verified, by folder name. Never a reason to skip verification."""

    def __init__(self, cache_file: Path | None = None):
        """Initialize the cache and load existing trust data."""
        if cache_file:
            self.cache_file = cache_file
        else:
            # Standard secure location (app data directory)
            self.cache_file = Path.home() / ".karcytics" / "trust_cache.json"

        self.cache_file.parent.mkdir(parents=True, exist_ok=True)
        self.data: dict[str, dict[str, Any]] = self._load()

    def _load(self) -> dict[str, dict[str, Any]]:
        """Load cache from disk."""
        if not self.cache_file.exists():
            return {}
        try:
            with open(self.cache_file) as f:
                return json.load(f)
        except Exception as e:
            logger.warning(f"Failed to load trust cache: {e}. Starting fresh.")
            return {}

    def _save(self) -> None:
        """Save cache to disk."""
        try:
            with open(self.cache_file, "w") as f:
                json.dump(self.data, f)
        except Exception as e:
            logger.error(f"Failed to save trust cache: {e}")

    def is_trusted(self, plugin_path: Path) -> bool:
        """Whether the folder's name, place and newest modification time match its record.

        True says nothing about its contents: use `TrustManager.verify_plugin` for that.
        """
        plugin_id = plugin_path.name
        if plugin_id not in self.data:
            return False

        cached_info = self.data[plugin_id]

        # Security: Also check that the path hasn't moved (optional, but good)
        if cached_info.get("abs_path") != str(plugin_path.absolute()):
            return False

        # Optimization: Check mtime
        current_mtime = self._get_directory_mtime(plugin_path)
        return current_mtime == cached_info.get("last_mtime")

    def mark_as_trusted(self, plugin_path: Path, trust_path: list | None = None) -> None:
        """Updates the cache with a newly verified plugin state."""
        plugin_id = plugin_path.name
        self.data[plugin_id] = {
            "abs_path": str(plugin_path.absolute()),
            "last_mtime": self._get_directory_mtime(plugin_path),
            "verified_at": os.path.getmtime(plugin_path),
            "trust_path": trust_path,
        }
        self._save()

    def _get_directory_mtime(self, path: Path) -> float:
        """Calculates the latest modification time for the entire directory recursively.

        This ensures that content changes in files are detected even if the
        directory mtime doesn't update.
        """
        max_mtime = os.path.getmtime(path)
        for root, _, files in os.walk(path):
            if "__pycache__" in root:
                continue
            for file in files:
                file_path = os.path.join(root, file)
                try:
                    max_mtime = max(max_mtime, os.path.getmtime(file_path))
                except OSError:
                    continue
        return max_mtime

    def clear(self) -> None:
        """Evict all trust records."""
        self.data = {}
        self._save()
