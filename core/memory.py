"""Persistent key-value memory store for Harness V2.

JSON-backed storage with auto-trim to prevent unbounded growth.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any


_MAX_STORE_SIZE = 1_000_000  # 1 MB


class Memory:
    """Simple persistent key-value store.

    Used by agents to persist cross-round notes and observations.
    """

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._data: dict[str, Any] = {}
        self._load()

    def _load(self) -> None:
        """Load memory from disk."""
        if self._path.exists():
            try:
                with open(self._path, "r", encoding="utf-8") as f:
                    self._data = json.load(f)
            except (json.JSONDecodeError, OSError):
                self._data = {}

    def _save(self) -> None:
        """Persist memory to disk."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._path, "w", encoding="utf-8") as f:
            json.dump(self._data, f, indent=2, ensure_ascii=False)
        self._trim_if_needed()

    def _trim_if_needed(self) -> None:
        """Trim oldest entries if store exceeds size limit."""
        if not self._path.exists():
            return
        size = self._path.stat().st_size
        if size <= _MAX_STORE_SIZE:
            return

        # Remove oldest 20% of entries
        keys = list(self._data.keys())
        to_remove = max(1, len(keys) // 5)
        for key in keys[:to_remove]:
            del self._data[key]
        self._save()

    def get(self, key: str, default: Any = None) -> Any:
        """Retrieve a value by key."""
        return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        """Store a value by key."""
        self._data[key] = value
        self._save()

    def append(self, key: str, value: Any) -> None:
        """Append a value to a list stored at key."""
        if key not in self._data:
            self._data[key] = []
        if not isinstance(self._data[key], list):
            self._data[key] = [self._data[key]]
        self._data[key].append(value)
        self._save()

    def delete(self, key: str) -> None:
        """Delete a key from the store."""
        self._data.pop(key, None)
        self._save()

    def keys(self) -> list[str]:
        """Return all keys."""
        return list(self._data.keys())

    def all(self) -> dict[str, Any]:
        """Return a copy of all data."""
        return dict(self._data)

    def clear(self) -> None:
        """Clear all stored data."""
        self._data = {}
        self._save()
