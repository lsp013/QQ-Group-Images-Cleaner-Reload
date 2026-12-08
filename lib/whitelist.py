"""A whitelist of image paths the user never wants flagged again.

The set is persisted in a small sqlite file next to the other caches (the same
idea as ``scan_cache.sqlite3``): an entry is stored as a normalised absolute
path, so the check costs one dict lookup per thumbnail and does not depend on
the file still existing.

Whitelisting is advisory only.  It never deletes anything and it never changes a
score -- it just paints the card green and lets the columns mark it, so a
whitelisted picture that really is NSFW stays visible.
"""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

from lib.core import app_data_dir

DEFAULT_WHITELIST_PATH = app_data_dir() / "whitelist.sqlite3"


def normalise(path: str) -> str:
    """One canonical spelling per file, so comparisons are stable."""

    try:
        return os.path.normcase(os.path.abspath(path))
    except (OSError, ValueError):
        return path


def _same(path: str, other: str) -> bool:
    return os.path.normcase(path) == os.path.normcase(other)


class Whitelist:
    def __init__(self, path: str | Path = DEFAULT_WHITELIST_PATH):
        self.path = Path(path)
        self._paths: set[str] = set()
        self._conn: sqlite3.Connection | None = None
        self.load()

    # ------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(self.path))
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS paths ("
                "path TEXT PRIMARY KEY, added_at REAL)"
            )
            self._conn.commit()
        return self._conn

    def load(self):
        self._paths.clear()
        try:
            conn = self._connect()
            for (path,) in conn.execute("SELECT path FROM paths"):
                self._paths.add(path)
        except (sqlite3.Error, OSError):
            # A broken whitelist must never stop the app from opening.
            self._paths.clear()

    # ------------------------------------------------------------------
    def __contains__(self, path: str) -> bool:
        return normalise(path) in self._paths

    def __len__(self) -> int:
        return len(self._paths)

    def paths(self) -> set[str]:
        return set(self._paths)

    def add(self, paths) -> int:
        """Add paths; returns how many were new."""

        fresh = []
        for path in paths:
            key = normalise(path)
            if not key or key in self._paths:
                continue
            self._paths.add(key)
            fresh.append((key, time.time()))
        if not fresh:
            return 0
        try:
            self._connect().executemany(
                "INSERT OR REPLACE INTO paths(path, added_at) VALUES (?, ?)", fresh
            )
            self._conn.commit()
        except (sqlite3.Error, OSError):
            pass
        return len(fresh)

    def discard(self, paths) -> int:
        keys = [normalise(path) for path in paths]
        keys = [key for key in keys if key in self._paths]
        if not keys:
            return 0
        for key in keys:
            self._paths.discard(key)
        try:
            self._connect().executemany(
                "DELETE FROM paths WHERE path = ?", [(key,) for key in keys]
            )
            self._conn.commit()
        except (sqlite3.Error, OSError):
            pass
        return len(keys)

    def clear(self) -> int:
        count = len(self._paths)
        self._paths.clear()
        try:
            conn = self._connect()
            conn.execute("DELETE FROM paths")
            conn.commit()
        except (sqlite3.Error, OSError):
            pass
        return count

    def close(self):
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None
