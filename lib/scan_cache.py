"""Persistent scan cache.

Walking the real QQ folder costs ~8 minutes (300k+ files spread over 200k
directories), so every scan used to start from zero.  This module stores the
metadata of the last scan in SQLite and lets the next start replay it
instantly.

Only file metadata is cached (path/size/ctime/mtime/atime) -- the same fields
``scan_files`` produces -- so a cached load is indistinguishable from a real
scan as far as the rest of the app is concerned.

Storage layout (v2, see ``_rebuild_v2``) keeps one row per file small enough
that the cache for a 317k-file folder stays around 36 MB instead of 150 MB:
paths are stored relative to their root and only once (``WITHOUT ROWID``
with the path as the primary key), and timestamps are integer milliseconds.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from pathlib import Path

from lib.cache_budget import (
    BUDGET_MB,
    checkpoint,
    compact,
    covering_root,
    db_size,
    join_root,
    normalise,
    over_budget,
    relative_to_root,
)
from lib.core import FileRecord, app_data_dir

# A cache file this old was written by v1 and has to be rebuilt: one root took
# ~494 bytes per row there, so 317k files occupied 296 MB + a 152 MB WAL.
SCHEMA_VERSION = 2


DEFAULT_SCAN_CACHE_PATH = app_data_dir() / "scan_cache.sqlite3"

# Serialises the one-time rebuild between the worker threads that each create
# their own ScanCache instance.
_MIGRATE_LOCK = threading.Lock()


def cache_key(root: str) -> str:
    """Normalise a folder path so "E:/a/b" and "E:\\a\\b" share one entry.

    The path arrives from a QLineEdit, a file dialog or QSettings, so the
    separators and letter case can differ between runs while the folder is the
    same one.
    """

    return os.path.normcase(os.path.normpath(str(root)))


def _relative_to(path: str, root: str) -> str | None:
    return relative_to_root(path, root)


def _join(root: str, rel: str) -> str:
    return join_root(root, rel)


class ScanCache:
    """SQLite store for one scan result per root folder."""

    def __init__(self, path: str | Path = DEFAULT_SCAN_CACHE_PATH):
        self.path = str(path)
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None

    # -- setup -----------------------------------------------------------
    def _connection(self) -> sqlite3.Connection:
        if self._conn is None:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            conn = self._open()
            self._conn = conn
            self._ensure_schema()
        return self._conn

    def _open(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _ensure_schema(self) -> None:
        conn = self._conn
        assert conn is not None
        if self._is_v2(conn):
            self._create_tables(conn)
            return
        if self._is_v1(conn):
            # Cheap path: the legacy layout is rebuilt into a fresh file, which
            # also reclaims the 152 MB WAL and the wasted index pages.
            with _MIGRATE_LOCK:
                if self._is_v1(conn):
                    self._rebuild_v2(conn)
            return
        self._create_tables(conn)

    @staticmethod
    def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
        try:
            rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        except sqlite3.Error:
            return set()
        return {row[1] for row in rows}

    def _is_v1(self, conn: sqlite3.Connection) -> bool:
        return "path" in self._table_columns(conn, "files")

    def _is_v2(self, conn: sqlite3.Connection) -> bool:
        columns = self._table_columns(conn, "files")
        return bool(columns) and "rel" in columns

    def _create_tables(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS meta ("
            " root TEXT PRIMARY KEY,"
            " scanned_at REAL NOT NULL,"
            " file_count INTEGER NOT NULL,"
            " display_root TEXT)"
        )
        if "display_root" not in self._table_columns(conn, "meta"):
            conn.execute("ALTER TABLE meta ADD COLUMN display_root TEXT")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS files ("
            " root TEXT NOT NULL,"
            " rel TEXT NOT NULL,"
            " size INTEGER NOT NULL,"
            " ctime INTEGER NOT NULL,"
            " mtime INTEGER NOT NULL,"
            " atime INTEGER NOT NULL,"
            " PRIMARY KEY (root, rel)) WITHOUT ROWID"
        )
        conn.commit()

    def _rebuild_v2(self, conn: sqlite3.Connection) -> None:
        """Copy the v1 rows into a compact file, then swap it in."""

        temp = f"{self.path}.migrating"
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(f"{temp}{suffix}")
            except OSError:
                pass

        fresh = sqlite3.connect(temp, check_same_thread=False)
        try:
            fresh.execute("PRAGMA auto_vacuum=INCREMENTAL")
            fresh.execute("PRAGMA journal_mode=WAL")
            fresh.execute("PRAGMA synchronous=NORMAL")
            fresh.execute(
                "CREATE TABLE meta ("
                " root TEXT PRIMARY KEY,"
                " scanned_at REAL NOT NULL,"
                " file_count INTEGER NOT NULL,"
                " display_root TEXT)"
            )
            fresh.execute(
                "CREATE TABLE files ("
                " root TEXT NOT NULL,"
                " rel TEXT NOT NULL,"
                " size INTEGER NOT NULL,"
                " ctime INTEGER NOT NULL,"
                " mtime INTEGER NOT NULL,"
                " atime INTEGER NOT NULL,"
                " PRIMARY KEY (root, rel)) WITHOUT ROWID"
            )

            cursor = conn.execute(
                "SELECT root, path, size, ctime, mtime, atime FROM files"
            )
            while True:
                batch = cursor.fetchmany(5000)
                if not batch:
                    break
                rows = []
                for root, path, size, ctime, mtime, atime in batch:
                    rel = _relative_to(path, root) or path
                    rows.append(
                        (
                            root,
                            rel,
                            size,
                            int(round(ctime * 1000)),
                            int(round(mtime * 1000)),
                            int(round(atime * 1000)),
                        )
                    )
                fresh.executemany(
                    "INSERT OR REPLACE INTO files"
                    " (root, rel, size, ctime, mtime, atime) VALUES (?,?,?,?,?,?)",
                    rows,
                )
            try:
                meta_rows = conn.execute(
                    "SELECT root, scanned_at, file_count FROM meta"
                ).fetchall()
            except sqlite3.Error:
                meta_rows = []
            fresh.executemany(
                "INSERT OR REPLACE INTO meta"
                " (root, scanned_at, file_count, display_root) VALUES (?,?,?,?)",
                [(root, stamp, count, root) for root, stamp, count in meta_rows],
            )

            # Carry the per-directory snapshot into the new file as well: it
            # lives in the same database and is what makes the *next* start
            # incremental instead of another 8-minute walk.
            roots = sorted(
                ((root, root) for root, _stamp, _count in meta_rows),
                key=lambda pair: len(pair[1]),
                reverse=True,
            )
            if "dir" in self._table_columns(conn, "dirs"):
                fresh.execute(
                    "CREATE TABLE dirs ("
                    " root TEXT NOT NULL,"
                    " rel TEXT NOT NULL,"
                    " mtime INTEGER NOT NULL,"
                    " file_count INTEGER NOT NULL,"
                    " PRIMARY KEY (root, rel)) WITHOUT ROWID"
                )
                dir_cursor = conn.execute("SELECT dir, mtime, file_count FROM dirs")
                while True:
                    batch = dir_cursor.fetchmany(5000)
                    if not batch:
                        break
                    rows = []
                    for directory, mtime, count in batch:
                        key, rel = "", directory
                        for root_key, display in roots:
                            found = _relative_to(directory, display)
                            if found is not None:
                                key, rel = root_key, found
                                break
                        rows.append(
                            (key, rel, int(round(mtime * 1000)), count)
                        )
                    fresh.executemany(
                        "INSERT OR REPLACE INTO dirs"
                        " (root, rel, mtime, file_count) VALUES (?,?,?,?)",
                        rows,
                    )
            fresh.commit()
            checkpoint(fresh)
        finally:
            fresh.close()

        conn.close()
        # Drop the old WAL sidecars first (an orphaned -wal next to a replaced
        # main file would be replayed into the new database), but replace the
        # main file atomically so a crash here can never lose both copies.
        for suffix in ("-wal", "-shm"):
            try:
                os.remove(f"{self.path}{suffix}")
            except OSError:
                pass
        os.replace(temp, self.path)
        self._conn = self._open()
        self._create_tables(self._conn)

    # -- housekeeping ----------------------------------------------------
    def prune_missing_roots(self) -> int:
        """Forget roots whose folder no longer exists (test leftovers, unplugged drives)."""

        removed = 0
        with self._lock:
            conn = self._connection()
            rows = conn.execute("SELECT root, display_root FROM meta").fetchall()
            for key, display in rows:
                target = display or key
                if os.path.isdir(target):
                    continue
                self._drop_root(conn, key)
                removed += 1
            if removed:
                conn.commit()
                checkpoint(conn)
        return removed

    @staticmethod
    def _drop_root(conn: sqlite3.Connection, key: str) -> None:
        """Delete one root from every table that carries it.

        ``dirs`` lives in the same file (written by ``incscan.DirSnapshot``), so
        forgetting a root here has to forget its directory snapshot too --
        otherwise evicted scans keep costing disk space.
        """

        conn.execute("DELETE FROM files WHERE root=?", (key,))
        conn.execute("DELETE FROM meta WHERE root=?", (key,))
        try:
            conn.execute("DELETE FROM dirs WHERE root=?", (key,))
        except sqlite3.Error:
            # Legacy ``dirs`` (absolute keys, one root at a time): nothing to
            # target, and ``DirSnapshot`` rebuilds it on next use anyway.
            pass

    @staticmethod
    def _eviction_candidate(rows: list[tuple[str, float, int]]) -> str | None:
        """Pick which cached root to forget first.

        A root nested inside another one is pure duplication -- ``dirname`` of
        the cached file already tells the app everything ``E:\\...\\Image``
        does -- so those go first, smallest first.  Only when no root is nested
        does age decide.
        """

        if not rows:
            return None
        keys = [normalise(row[0]) for row in rows]
        nested: list[tuple[int, float, str]] = []
        for index, (root, stamp, count) in enumerate(rows):
            own = keys[index] + os.sep
            for other_index, other in enumerate(keys):
                if other_index == index:
                    continue
                if own.startswith(other + os.sep):
                    nested.append((count, stamp, root))
                    break
        if nested:
            nested.sort(key=lambda item: (item[0], item[1]))
            return nested[0][2]
        return min(rows, key=lambda row: row[1])[0]

    def enforce_budget(self, budget_mb: float | None = None) -> int:
        """Drop cached scans until the file fits its budget.

        Deleting rows does not give the space back on its own, so the file is
        compacted afterwards -- otherwise the cache would keep its peak size
        forever even after the old scans are gone.
        """

        budget = BUDGET_MB["scan_cache"] if budget_mb is None else budget_mb
        evicted = 0
        with self._lock:
            conn = self._connection()
            checkpoint(conn)
            try:
                conn.execute(
                    "DELETE FROM dirs WHERE root NOT IN (SELECT root FROM meta)"
                )
                conn.commit()
            except sqlite3.Error:
                pass
            while over_budget(self.path, budget):
                rows = conn.execute(
                    "SELECT root, scanned_at, file_count FROM meta"
                ).fetchall()
                candidate = self._eviction_candidate(rows)
                if candidate is None:
                    compact(conn, self.path)
                    break
                self._drop_root(conn, candidate)
                conn.commit()
                evicted += 1
                compact(conn, self.path)
        return evicted

    def db_size(self) -> int:
        with self._lock:
            checkpoint(self._connection())
        return db_size(self.path)

    # -- write -----------------------------------------------------------
    def save(self, root: str, records: list[FileRecord]) -> None:
        """Replace the stored result for ``root`` with ``records``."""

        key = cache_key(root)
        display = os.path.normpath(str(root))
        sql = (
            "INSERT OR REPLACE INTO files (root, rel, size, ctime, mtime, atime)"
            " VALUES (?,?,?,?,?,?)"
        )

        def iter_rows():
            for record in records:
                rel = _relative_to(record.path, display)
                if rel is None:
                    rel = _relative_to(record.path, key) or record.path
                yield (
                    key,
                    rel,
                    record.size,
                    int(round(record.created_time * 1000)),
                    int(round(record.modified_time * 1000)),
                    int(round(record.accessed_time * 1000)),
                )

        # Stream bounded batches instead of retaining another 300k-row tuple
        # list beside the already resident FileRecord objects.
        with self._lock:
            conn = self._connection()
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("DELETE FROM files WHERE root=?", (key,))
                batch = []
                for row in iter_rows():
                    batch.append(row)
                    if len(batch) >= 5000:
                        conn.executemany(sql, batch)
                        batch.clear()
                if batch:
                    conn.executemany(sql, batch)
                conn.execute(
                    "INSERT INTO meta (root, scanned_at, file_count, display_root)"
                    " VALUES (?,?,?,?) ON CONFLICT(root) DO UPDATE SET"
                    " scanned_at=excluded.scanned_at,"
                    " file_count=excluded.file_count,"
                    " display_root=excluded.display_root",
                    (key, time.time(), len(records), display),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            # Without this the WAL keeps every page of the batch: a 317k-row
            # insert left a 152 MB sidecar behind.
            checkpoint(conn)
        self.prune_missing_roots()
        self.enforce_budget()

    def remove_paths(self, paths, root: str | None = None) -> None:
        """Drop single entries (after a delete or move) without a full rewrite."""

        path_list = [str(path) for path in paths]
        if not path_list:
            return
        with self._lock:
            conn = self._connection()
            if root is not None:
                # The rows may live under an ancestor root (a scan of
                # ``…\Image`` answers for ``…\Image\Group2``), so delete by
                # whichever root actually holds them.
                found = covering_root(conn, cache_key(root))
                keys = [found] if found is not None else []
            else:
                keys = [
                    (key, display or key)
                    for key, display in conn.execute(
                        "SELECT root, display_root FROM meta"
                    )
                ]
            # One statement per few hundred rows: sqlite's per-statement
            # overhead dominated when a 3000-file delete issued 3000 DELETEs.
            chunk = 400
            for key, display in keys:
                rels = [_relative_to(path, display) for path in path_list]
                rels = [rel for rel in rels if rel is not None]
                for start in range(0, len(rels), chunk):
                    batch = rels[start : start + chunk]
                    if not batch:
                        continue
                    placeholders = ",".join("?" * len(batch))
                    conn.execute(
                        f"DELETE FROM files WHERE root=? AND rel IN ({placeholders})",
                        [key, *batch],
                    )
            conn.commit()

    def clear(self, root: str) -> None:
        key = cache_key(root)
        with self._lock:
            conn = self._connection()
            self._drop_root(conn, key)
            conn.commit()

    # -- read ------------------------------------------------------------
    def scanned_at(self, root: str) -> float | None:
        key = cache_key(root)
        with self._lock:
            conn = self._connection()
            found = covering_root(conn, key)
            if found is None:
                return None
            row = conn.execute(
                "SELECT scanned_at FROM meta WHERE root=?", (found[0],)
            ).fetchone()
        return float(row[0]) if row else None

    def has_cache(self, root: str) -> bool:
        return self.scanned_at(root) is not None

    def age_seconds(self, root: str) -> float | None:
        stamp = self.scanned_at(root)
        return None if stamp is None else max(0.0, time.time() - stamp)

    def load(self, root: str) -> list[FileRecord]:
        """Replay the stored scan; returns [] when nothing is cached.

        A cache written for an ancestor folder answers for its children: a scan
        of ``…\\Image`` contains every ``…\\Image\\Group2`` file, so the rows are
        filtered down instead of forcing another 500-second walk.
        """

        key = cache_key(root)
        with self._lock:
            conn = self._connection()
            found = covering_root(conn, key)
            if found is None:
                return []
            base_key, display = found
            cursor = conn.execute(
                "SELECT rel, size, ctime, mtime, atime FROM files WHERE root=?",
                (base_key,),
            )
            wanted = os.path.normpath(str(root))
            if base_key == key:
                return [
                    FileRecord(
                        _join(display, rel),
                        size,
                        ctime / 1000.0,
                        mtime / 1000.0,
                        atime / 1000.0,
                    )
                    for rel, size, ctime, mtime, atime in cursor
                ]

            sub_root = _relative_to(wanted, display)
            if sub_root is None:
                return []
            # Keep Windows' case-insensitive path semantics. A binary SQL range
            # would silently miss rows when the requested casing differs.
            prefix = os.path.normcase(sub_root) + os.sep
            records: list[FileRecord] = []
            norm_sub_root = os.path.normcase(sub_root)
            for rel, size, ctime, mtime, atime in cursor:
                name = os.path.normcase(rel)
                if name != norm_sub_root and not name.startswith(prefix):
                    continue
                tail = rel[len(sub_root) + 1 :] if name != norm_sub_root else ""
                if not tail:
                    continue
                records.append(
                    FileRecord(
                        _join(wanted, tail),
                        size,
                        ctime / 1000.0,
                        mtime / 1000.0,
                        atime / 1000.0,
                    )
                )
            return records

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    checkpoint(self._conn)
                    self._conn.commit()
                except sqlite3.Error:
                    pass
                self._conn.close()
                self._conn = None


def describe_age(seconds: float | None, lang: str = "zh") -> str:
    """Human readable cache age ("刚刚" / "3 小时前")."""

    if seconds is None:
        return ""
    minutes = int(seconds // 60)
    if minutes < 1:
        return "刚刚" if lang == "zh" else "just now"
    if minutes < 60:
        return f"{minutes} 分钟前" if lang == "zh" else f"{minutes} min ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours} 小时前" if lang == "zh" else f"{hours} h ago"
    days = hours // 24
    return f"{days} 天前" if lang == "zh" else f"{days} d ago"
