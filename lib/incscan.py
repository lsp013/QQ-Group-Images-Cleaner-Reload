"""Incremental rescan: re-walk the tree but only pay for directories that moved.

A full walk of the QQ image tree costs ~500 s for ~200k directories / 318k
files, and almost all of that is ``os.scandir`` itself, so threading does not
help (measured 0.94x / 1.24x / 1.32x at 4 / 8 / 12 threads).

What we can skip is the *stat* of every file: the parent directory's mtime only
changes when an entry is added, removed or renamed.  When a directory's mtime
matches what we recorded, its file list is reused verbatim from the cache and no
file is stat'ed at all; only directories whose mtime moved get scanned.

Correctness notes:

* A file whose *content* is overwritten in place keeps the same name and the
  parent mtime may or may not change, so reused entries keep the size/mtime the
  cache already stored.  Callers that care about byte-exact freshness should use
  a full scan (the "重新扫描" button always does).
* ``_NSFW`` / ``_REVIEW`` are never descended into, exactly like a full scan.
* If a directory cannot be read it is dropped from the result rather than
  silently kept.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path

from lib.cache_budget import (
    checkpoint,
    covering_root,
    join_root,
    normalise,
    relative_to_root,
)
from lib.core import QUARANTINE_FOLDERS, FileRecord, dir_key

# NTFS commits a directory's timestamp lazily: the mtime read from the parent's
# directory entry during a scan can be a few milliseconds older than what a
# later ``os.stat`` reports, which would make the very next incremental pass
# rescan those directories for nothing.  A 20 ms window absorbs that without
# hiding a real change (a file added 20 ms after a snapshot is vanishingly rare
# and the following scan picks it up anyway).
MTIME_TOLERANCE = 0.02


class DirSnapshot:
    """Per-directory stat bookkeeping for incremental scans.

    Stored in the same SQLite file as the scan cache, one row per directory.
    Rows are keyed by (root, relative path) with ``WITHOUT ROWID`` and integer
    milliseconds: the old shape kept the absolute path twice (table + primary
    key index) plus a float mtime, which cost ~220 bytes per directory -- about
    107 MB for the real QQ tree's 487k directories.
    """

    def __init__(self, path: str | Path):
        self.path = str(path)
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None

    def _connection(self) -> sqlite3.Connection:
        if self._conn is None:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.path, check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            if not self._rebuild_if_legacy(conn):
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS dirs ("
                    " root TEXT NOT NULL,"
                    " rel TEXT NOT NULL,"
                    " mtime INTEGER NOT NULL,"
                    " file_count INTEGER NOT NULL,"
                    " PRIMARY KEY (root, rel)) WITHOUT ROWID"
                )
            conn.commit()
            self._conn = conn
        return self._conn

    def _rebuild_if_legacy(self, conn: sqlite3.Connection) -> bool:
        """Convert the v1 ``dirs`` table (absolute path, float mtime) in place.

        Returns True when a rebuild happened.  Roots come from the ``meta``
        table that ``ScanCache`` keeps in the same file; a directory that
        matches no root keeps its absolute path as the relative part, which
        ``join_root`` resolves back to the same string.
        """

        try:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(dirs)")}
        except sqlite3.Error:
            return False
        if not columns or "dir" not in columns:
            return False

        try:
            roots = [
                (row[0], row[1] or row[0])
                for row in conn.execute("SELECT root, display_root FROM meta")
            ]
        except sqlite3.Error:
            roots = []
        # Longest root first so a nested root wins over its parent.
        roots.sort(key=lambda pair: len(pair[1]), reverse=True)

        conn.execute(
            "CREATE TABLE IF NOT EXISTS dirs_v2 ("
            " root TEXT NOT NULL,"
            " rel TEXT NOT NULL,"
            " mtime INTEGER NOT NULL,"
            " file_count INTEGER NOT NULL,"
            " PRIMARY KEY (root, rel)) WITHOUT ROWID"
        )
        cursor = conn.execute("SELECT dir, mtime, file_count FROM dirs")
        while True:
            batch = cursor.fetchmany(5000)
            if not batch:
                break
            rows = []
            for directory, mtime, count in batch:
                key, rel = "", directory
                for root_key, display in roots:
                    found = relative_to_root(directory, display)
                    if found is not None:
                        key, rel = root_key, found
                        break
                rows.append((key, rel, int(round(mtime * 1000)), count))
            conn.executemany(
                "INSERT OR REPLACE INTO dirs_v2 (root, rel, mtime, file_count)"
                " VALUES (?,?,?,?)",
                rows,
            )
        conn.execute("DROP TABLE dirs")
        conn.execute("ALTER TABLE dirs_v2 RENAME TO dirs")
        conn.commit()
        return True

    def load(self, root: str | None = None) -> dict[str, tuple[float, int]]:
        """{normalised dir path: (mtime, file_count)} for ``root``.

        Like ``ScanCache.load``, a snapshot of an ancestor folder answers for a
        child folder: the rows are re-rooted instead of forcing a full walk.
        """

        with self._lock:
            conn = self._connection()
            if root is None:
                rows = conn.execute(
                    "SELECT root, rel, mtime, file_count FROM dirs"
                ).fetchall()
                display = {
                    key: (value or key)
                    for key, value in conn.execute(
                        "SELECT root, display_root FROM meta"
                    ).fetchall()
                }
                pairs = [
                    (join_root(display.get(key, key), rel), mtime, count)
                    for key, rel, mtime, count in rows
                ]
            else:
                found = covering_root(conn, normalise(root))
                if found is None:
                    return {}
                base_key, base_display = found
                cursor = conn.execute(
                    "SELECT rel, mtime, file_count FROM dirs WHERE root=?",
                    (base_key,),
                )
                base = base_display or base_key
                if base_key != normalise(root):
                    wanted = os.path.normpath(str(root))
                    sub_root = relative_to_root(wanted, base)
                    if sub_root is None:
                        return {}
                    prefix = os.path.normcase(sub_root) + os.sep
                    normalised_sub_root = os.path.normcase(sub_root)
                    re_rooted: dict[str, tuple[float, int]] = {}
                    for rel, mtime, count in cursor:
                        name = os.path.normcase(rel)
                        if name == normalised_sub_root:
                            # The child folder itself is a row of the parent.
                            re_rooted[dir_key(wanted)] = (mtime / 1000.0, count)
                        elif name.startswith(prefix):
                            sub = rel[len(sub_root) + 1 :]
                            re_rooted[dir_key(join_root(wanted, sub))] = (
                                mtime / 1000.0,
                                count,
                            )
                    return re_rooted
                pairs = [
                    (join_root(base, rel), mtime, count)
                    for rel, mtime, count in cursor
                ]
        return {
            dir_key(directory): (mtime / 1000.0, count)
            for directory, mtime, count in pairs
        }

    def save(self, stats: dict[str, tuple[float, int]], root: str | None = None) -> None:
        """Replace the snapshot for ``root`` (all rows when ``root`` is None)."""

        key = normalise(root) if root else ""
        display = os.path.normpath(str(root)) if root else ""

        def iter_rows():
            for directory, (mtime, count) in stats.items():
                rel = relative_to_root(directory, display) if display else None
                yield (
                    key,
                    rel if rel is not None else directory,
                    int(round(mtime * 1000)),
                    count,
                )

        with self._lock:
            conn = self._connection()
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("DELETE FROM dirs WHERE root=?", (key,))
                batch = []
                sql = (
                    "INSERT OR REPLACE INTO dirs (root, rel, mtime, file_count)"
                    " VALUES (?,?,?,?)"
                )
                for row in iter_rows():
                    batch.append(row)
                    if len(batch) >= 5000:
                        conn.executemany(sql, batch)
                        batch.clear()
                if batch:
                    conn.executemany(sql, batch)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            checkpoint(conn)

    def clear(self) -> None:
        with self._lock:
            conn = self._connection()
            conn.execute("DELETE FROM dirs")
            conn.commit()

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


def collect_dir_stats(records: list[FileRecord]) -> dict[str, tuple[float, int]]:
    """Build the snapshot a full scan implies: dir -> (mtime, file count)."""

    counts: dict[str, int] = {}
    for record in records:
        key = dir_key(os.path.dirname(record.path))
        counts[key] = counts.get(key, 0) + 1

    stats: dict[str, tuple[float, int]] = {}
    for key, count in counts.items():
        try:
            mtime = os.stat(key).st_mtime
        except OSError:
            continue
        stats[key] = (mtime, count)
    return stats


class IncrementalScan:
    """Walk ``root`` reusing cached file lists for unchanged directories."""

    def __init__(
        self,
        root_path: str,
        cached: list[FileRecord],
        snapshot: dict[str, tuple[float, int]],
        progress_callback=None,
        cancel_token=None,
    ):
        self.root = Path(root_path)
        self.cached = cached
        self.snapshot = snapshot
        self.progress_callback = progress_callback
        self.cancel_token = cancel_token
        self.stats: dict[str, tuple[float, int]] = {}
        self.reused_dirs = 0
        self.scanned_dirs = 0
        self.reused_files = 0
        self.scanned_files = 0

        self._by_dir: dict[str, list[FileRecord]] = {}
        for record in cached:
            self._by_dir.setdefault(dir_key(os.path.dirname(record.path)), []).append(record)

        # Children can only be known without a scandir when the parent mtime is
        # unchanged (adding or removing an entry bumps it), so the cached tree
        # is an exact map of the directories that exist.
        self._children: dict[str, list[str]] = {}
        self._children_by_name: dict[str, dict[str, str]] = {}
        for key in snapshot:
            parent = dir_key(os.path.dirname(key))
            if parent != key:
                child_name = os.path.basename(key)
                self._children.setdefault(parent, []).append(key)
                self._children_by_name.setdefault(parent, {})[os.path.normcase(child_name)] = key

    # -- helpers ---------------------------------------------------------
    def _raise_if_canceled(self) -> None:
        token = self.cancel_token
        if token is None:
            return
        if callable(token) and token():
            from lib.core import ScanCanceled

            raise ScanCanceled()
        if hasattr(token, "is_set") and token.is_set():
            from lib.core import ScanCanceled

            raise ScanCanceled()

    def _record_entry(self, entry: os.DirEntry, out: list[FileRecord]) -> None:
        try:
            stat = entry.stat(follow_symlinks=False)
        except OSError:
            return
        out.append(
            FileRecord(
                path=entry.path,
                size=stat.st_size,
                created_time=stat.st_ctime,
                modified_time=stat.st_mtime,
                accessed_time=stat.st_atime,
            )
        )
        self.scanned_files += 1

    def _scan_dir(self, path: str, out: list[FileRecord]) -> None:
        """Scan one directory whose mtime moved (or that is new)."""

        self._raise_if_canceled()
        try:
            mtime = os.stat(path).st_mtime
        except OSError:
            return
        files = 0
        parent_key = dir_key(path)
        known_children = self._children_by_name.get(parent_key, {})
        try:
            with os.scandir(path) as iterator:
                for entry in iterator:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name in QUARANTINE_FOLDERS:
                                continue
                            child_key = known_children.get(os.path.normcase(entry.name))
                            if child_key is not None:
                                self._visit(child_key, out)
                            else:
                                self._scan_dir(entry.path, out)
                        elif entry.is_file(follow_symlinks=False):
                            self._record_entry(entry, out)
                            files += 1
                    except OSError:
                        continue
        except OSError:
            return

        self.scanned_dirs += 1
        self.stats[dir_key(path)] = (mtime, files)

    def _visit(self, path: str, out: list[FileRecord]) -> None:
        self._raise_if_canceled()
        try:
            mtime = os.stat(path).st_mtime
        except OSError:
            return
        key = dir_key(path)
        known = self.snapshot.get(key)
        if known is not None and abs(known[0] - mtime) <= MTIME_TOLERANCE:
            # Nothing added, removed or renamed here: reuse the file list and
            # walk the cached children without another scandir.
            records = self._by_dir.get(key, ())
            out.extend(records)
            self.reused_dirs += 1
            self.reused_files += len(records)
            self.stats[key] = (mtime, len(records))
            for child in self._children.get(key, ()):
                self._visit(child, out)
            return
        self._scan_dir(path, out)

    # -- entry point -----------------------------------------------------
    def run(self) -> list[FileRecord]:
        self._raise_if_canceled()
        records: list[FileRecord] = []
        try:
            entries = list(os.scandir(self.root))
            root_mtime = os.stat(self.root).st_mtime
        except OSError:
            return records

        # The root's own files are reused the same way as any other directory;
        # the entries list is still read so the progress bar has a total.
        root_key = dir_key(str(self.root))
        known_root = self.snapshot.get(root_key)
        root_unchanged = (
            known_root is not None and abs(known_root[0] - root_mtime) <= MTIME_TOLERANCE
        )
        if root_unchanged:
            cached_files = self._by_dir.get(root_key, ())
            records.extend(cached_files)
            self.reused_dirs += 1
            self.reused_files += len(cached_files)
            self.stats[root_key] = (root_mtime, len(cached_files))
        else:
            root_files = 0
            for entry in entries:
                try:
                    if entry.is_file(follow_symlinks=False):
                        self._record_entry(entry, records)
                        root_files += 1
                except OSError:
                    pass
            self.stats[root_key] = (root_mtime, root_files)

        total = max(len(entries), 1)
        for index, entry in enumerate(entries, start=1):
            self._raise_if_canceled()
            try:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name not in QUARANTINE_FOLDERS:
                        self._visit(entry.path, records)
            except OSError:
                pass
            if self.progress_callback:
                self.progress_callback(index, total)
        return records

    def summary(self) -> str:
        return (
            f"dirs reused {self.reused_dirs} / scanned {self.scanned_dirs}; "
            f"files reused {self.reused_files} / stat'ed {self.scanned_files}"
        )
