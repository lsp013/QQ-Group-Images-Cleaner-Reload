"""Size budgets for the SQLite caches.

Every cache here is a convenience -- the data can always be recomputed, just
more slowly -- so the right policy is a hard size budget: when a file grows past
its share, the oldest entries are dropped and the file is compacted.  That way
the caches never become something the user has to notice, or delete by hand.

The budgets deliberately sum to a little under 100 MB.
"""

from __future__ import annotations

import os
import sqlite3

# Per-cache ceilings in megabytes.  The scan cache is the only big one: the
# real QQ folder is ~317k files (~36 MB as rows) plus ~487k directories of
# snapshot (~24 MB), so one root needs ~60 MB and the ceiling leaves a little
# headroom rather than immediately evicting the folder the user is looking at.
BUDGET_MB = {
    "scan_cache": 72,
    "nsfw_cache": 12,
    "screenshot_cache": 8,
    "category_cache": 6,
}
TOTAL_BUDGET_MB = sum(BUDGET_MB.values())


def db_size(path: str | os.PathLike) -> int:
    """Size of a SQLite database including its WAL sidecars."""

    total = 0
    for suffix in ("", "-wal", "-shm"):
        try:
            total += os.path.getsize(f"{path}{suffix}")
        except OSError:
            pass
    return total


def checkpoint(conn: sqlite3.Connection) -> None:
    """Fold the WAL back into the main file so the sidecar cannot grow forever.

    A long batch insert into a WAL database leaves every rewritten page in the
    -wal file until a checkpoint runs, and nothing here runs long enough to
    trigger sqlite's automatic one.  That is how a 300 MB cache ended up with a
    150 MB -wal file next to it.
    """

    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.Error:
        pass


def compact(conn: sqlite3.Connection, path: str | os.PathLike) -> None:
    """Return freed pages to the filesystem (deleting rows alone does not)."""

    try:
        conn.execute("VACUUM")
        checkpoint(conn)
    except sqlite3.Error:
        pass


def over_budget(path: str | os.PathLike, budget_mb: float) -> bool:
    return db_size(path) > budget_mb * 1024 * 1024


def trim_oldest_rows(
    conn: sqlite3.Connection,
    path: str | os.PathLike,
    budget_mb: float,
    table: str,
    max_rounds: int = 6,
) -> int:
    """Drop the oldest rows of ``table`` until the file fits the budget.

    Rows go in insertion order, which is the closest thing to "least recently
    added" these caches have -- they only ever insert.
    """

    removed = 0
    for _ in range(max_rounds):
        if not over_budget(path, budget_mb):
            break
        try:
            total = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        except sqlite3.Error:
            return removed
        if not total:
            break
        chunk = max(1000, total // 8)
        try:
            cursor = conn.execute(
                f"DELETE FROM {table} WHERE rowid IN"
                f" (SELECT rowid FROM {table} ORDER BY rowid LIMIT ?)",
                (chunk,),
            )
            conn.commit()
            removed += max(cursor.rowcount, 0)
        except sqlite3.Error:
            break
        compact(conn, path)
    return removed


def describe_mb(size: int) -> str:
    return f"{size / (1024 * 1024):.1f} MB"


def maintain(
    conn: sqlite3.Connection,
    path: str | os.PathLike,
    budget_mb: float,
    table: str,
    force: bool = False,
) -> int:
    """Checkpoint, then shrink ``table`` if the file went over budget.

    Called from the score caches' ``commit()``.  The size check is one or two
    ``os.stat`` per flush, and the expensive part (VACUUM) only runs once a
    cache actually crosses its ceiling.
    """

    checkpoint(conn)
    if not force and not over_budget(path, budget_mb):
        return 0
    if not over_budget(path, budget_mb):
        return 0
    return trim_oldest_rows(conn, path, budget_mb, table)


# -- path helpers shared by the caches -----------------------------------
def normalise(root: str) -> str:
    """Key form for a folder path ("E:/a/b" and "E:\\a\\b" agree)."""

    return os.path.normcase(os.path.normpath(str(root)))


def relative_to_root(path: str, root: str) -> str | None:
    """``path`` below ``root`` expressed relative to it, else None.

    The comparison normcases both sides, the returned slice keeps the original
    spelling of ``path``.  Storing the relative half is what lets a row cost
    ~114 bytes instead of ~494: the root path is written once per row otherwise.
    """

    if not root:
        return None
    prefix = normalise(root)
    if not prefix.endswith(os.sep):
        prefix += os.sep
    candidate = normalise(path)
    if candidate == prefix.rstrip(os.sep):
        return None
    if not candidate.startswith(prefix):
        return None
    return path[len(prefix) :]


def join_root(root: str, rel: str) -> str:
    """Inverse of ``relative_to_root``, tolerating absolute leftovers."""

    return os.path.join(root, rel) if root else rel


def covering_root(
    conn: sqlite3.Connection, key: str
) -> tuple[str, str] | None:
    """Deepest cached root that contains ``key`` (itself included).

    The user can point the app at ``…\\100000001\\Image`` or at its
    ``…\\Image\\Group2`` child; a scan of the parent already contains every file
    the child has, so a cached parent answers for the child too (the rows are
    filtered by the caller).  This is what keeps the cache useful when the
    remembered folder differs from the one that was scanned last.
    """

    key = normalise(key)
    best: tuple[str, str] | None = None
    try:
        rows = conn.execute("SELECT root, display_root FROM meta").fetchall()
    except sqlite3.Error:
        return None
    for root_key, display in rows:
        root_key = normalise(root_key)
        name = display or root_key
        if key == root_key:
            return root_key, name
        if key.startswith(root_key + os.sep):
            if best is None or len(root_key) > len(best[0]):
                best = (root_key, name)
    return best
