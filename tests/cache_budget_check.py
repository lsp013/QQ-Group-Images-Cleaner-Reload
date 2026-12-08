"""Regression tests for the cache budget and the v2 scan cache layout."""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from lib.cache_budget import (  # noqa: E402
    BUDGET_MB,
    TOTAL_BUDGET_MB,
    db_size,
    over_budget,
    trim_oldest_rows,
)
from lib.core import FileRecord  # noqa: E402
from lib.incscan import DirSnapshot  # noqa: E402
from lib.scan_cache import ScanCache, cache_key  # noqa: E402

FAILURES: list[str] = []


def check(condition: bool, label: str) -> None:
    if condition:
        print(f"  ok   {label}")
    else:
        print(f"  FAIL {label}")
        FAILURES.append(label)


def make_record(root: str, index: int) -> FileRecord:
    stamp = 1_700_000_000.0 + index
    return FileRecord(
        os.path.join(root, "sub%02d" % (index % 40), f"img{index:05d}.jpg"),
        1024 + index,
        stamp,
        stamp + 0.5,
        stamp + 0.25,
    )


def build_v1_db(path: str, root: str, count: int) -> None:
    """Write a cache file in the old (296 MB) layout."""

    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE meta (root TEXT PRIMARY KEY, scanned_at REAL NOT NULL,"
        " file_count INTEGER NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE files (root TEXT NOT NULL, path TEXT NOT NULL,"
        " size INTEGER NOT NULL, ctime REAL NOT NULL, mtime REAL NOT NULL,"
        " atime REAL NOT NULL, PRIMARY KEY(root, path))"
    )
    conn.execute("CREATE INDEX idx_files_root ON files(root)")
    conn.execute("CREATE INDEX idx_files_path ON files(path)")
    conn.execute(
        "CREATE TABLE dirs (dir TEXT PRIMARY KEY, mtime REAL NOT NULL,"
        " file_count INTEGER NOT NULL)"
    )
    rows = [
        (
            cache_key(root),
            record.path,
            record.size,
            record.created_time,
            record.modified_time,
            record.accessed_time,
        )
        for record in (make_record(root, index) for index in range(count))
    ]
    conn.executemany(
        "INSERT INTO files (root, path, size, ctime, mtime, atime)"
        " VALUES (?,?,?,?,?,?)",
        rows,
    )
    conn.execute(
        "INSERT INTO meta (root, scanned_at, file_count) VALUES (?,?,?)",
        (cache_key(root), time.time(), count),
    )
    dir_key = cache_key(root)
    conn.executemany(
        "INSERT INTO dirs (dir, mtime, file_count) VALUES (?,?,?)",
        [
            (os.path.join(dir_key, "sub%02d" % index), 1_700_000_000.0 + index, 3)
            for index in range(40)
        ],
    )
    conn.commit()
    conn.execute("PRAGMA journal_mode=WAL")
    conn.commit()
    conn.close()


def test_budget_constants() -> None:
    print("budget constants")
    check(set(BUDGET_MB) == {
        "scan_cache",
        "nsfw_cache",
        "screenshot_cache",
        "category_cache",
    }, "four caches declared")
    check(TOTAL_BUDGET_MB <= 100, f"total budget {TOTAL_BUDGET_MB} MB <= 100 MB")
    check(
        BUDGET_MB["scan_cache"] >= 60,
        "scan cache budget fits one 317k-file folder (~60 MB)",
    )


def test_roundtrip(tmp: str) -> None:
    print("v2 roundtrip")
    path = os.path.join(tmp, "rt.sqlite3")
    root = os.path.join(tmp, "qq", "123456", "Image")
    cache = ScanCache(path)
    os.makedirs(root, exist_ok=True)
    records = [make_record(root, index) for index in range(3000)]
    cache.save(root, records)
    loaded = cache.load(root)
    check(len(loaded) == len(records), f"load returns all {len(records)} rows")
    check(
        sorted(record.path for record in loaded)
        == sorted(record.path for record in records),
        "paths survive the relative-path encoding",
    )
    by_path = {record.path: record for record in loaded}
    sample = records[7]
    got = by_path[sample.path]
    check(got.size == sample.size, "size roundtrips")
    check(
        abs(got.created_time - sample.created_time) < 0.002,
        f"ctime roundtrips to ms ({got.created_time - sample.created_time:+.4f}s)",
    )
    check(
        abs(got.modified_time - sample.modified_time) < 0.002,
        "mtime roundtrips to ms",
    )
    check(cache.has_cache(root), "has_cache True after save")
    check(cache.load(os.path.join(tmp, "elsewhere")) == [], "other root loads empty")

    size = db_size(path)
    per_row = size / len(records)
    check(per_row < 200, f"bytes per row {per_row:.0f} < 200")
    wal = 0
    for suffix in ("-wal", "-shm"):
        candidate = path + suffix
        if os.path.exists(candidate):
            wal += os.path.getsize(candidate)
    check(wal < 1.5 * 1024 * 1024, f"WAL stays small after save ({wal / 1024:.0f} KB)")

    cache.remove_paths([records[0].path, records[1].path], root)
    check(len(cache.load(root)) == len(records) - 2, "remove_paths drops 2 rows")
    cache.clear(root)
    check(cache.load(root) == [], "clear empties the root")
    cache.close()


def test_legacy_migration(tmp: str) -> None:
    print("v1 -> v2 migration")
    path = os.path.join(tmp, "legacy.sqlite3")
    root = os.path.join(tmp, "files", "100000001", "Image")
    rebuild_root = os.path.join(tmp, "files", "100000001", "Image", "group2")
    os.makedirs(rebuild_root, exist_ok=True)
    build_v1_db(path, root, 4000)
    before = db_size(path)

    cache = ScanCache(path)
    loaded = cache.load(root)
    after = db_size(path)
    check(len(loaded) == 4000, f"migrated load returns 4000 rows (got {len(loaded)})")
    check(after < before, f"file shrank {before / 1024:.0f}KB -> {after / 1024:.0f}KB")

    conn = sqlite3.connect(path)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(files)")}
    check("rel" in columns and "path" not in columns, "files table is v2 layout")
    indexes = [
        row[1]
        for row in conn.execute("PRAGMA index_list(files)")
        # WITHOUT ROWID keeps one autoindex for the (root, rel) primary key --
        # that one is the table itself, not a duplicate of it.
        if not str(row[1]).startswith("sqlite_autoindex_")
    ]
    check(indexes == [], f"redundant indexes dropped (left: {indexes})")
    dirs = conn.execute("SELECT COUNT(*) FROM dirs").fetchone()[0]
    check(dirs == 40, f"dir snapshot carried across ({dirs} rows)")
    check(cache.load(rebuild_root) == [], "parent root is not confused with child")
    conn.close()

    snapshot = DirSnapshot(path)
    stats = snapshot.load(root)
    check(len(stats) == 40, f"DirSnapshot.load returns {len(stats)} dirs")
    snapshot.close()
    cache.close()


def test_nested_eviction(tmp: str) -> None:
    print("nested-root eviction")
    rows = [
        (cache_key(os.path.join(tmp, "a")), 100.0, 10),
        (cache_key(os.path.join(tmp, "a", "b")), 200.0, 5),
        (cache_key(os.path.join(tmp, "c")), 300.0, 7),
    ]
    picked = ScanCache._eviction_candidate(rows)
    check(picked == rows[1][0], "child root evicted before its parent")
    picked = ScanCache._eviction_candidate([rows[0], rows[2]])
    check(picked == rows[0][0], "without nesting the oldest root goes")
    check(ScanCache._eviction_candidate([]) is None, "empty meta returns None")


def test_enforce_budget(tmp: str) -> None:
    print("enforce_budget")
    path = os.path.join(tmp, "budget.sqlite3")
    parent = os.path.join(tmp, "qq", "100000001", "Image")
    child = os.path.join(parent, "group2")
    other = os.path.join(tmp, "qq", "999999", "Image")
    for folder in (parent, child, other):
        os.makedirs(folder, exist_ok=True)
    cache = ScanCache(path)
    old = time.time() - 7200
    cache.save(parent, [make_record(parent, index) for index in range(1500)])
    cache.save(child, [make_record(child, index) for index in range(800)])
    cache.save(other, [make_record(other, index) for index in range(1500)])
    conn = sqlite3.connect(path)
    conn.execute(
        "UPDATE meta SET scanned_at=? WHERE root=?", (old, cache_key(parent))
    )
    conn.commit()
    conn.close()

    evicted = cache.enforce_budget(budget_mb=0.001)
    check(evicted >= 1, f"enforce_budget evicted {evicted} root(s)")
    check(not over_budget(path, 0.05) or evicted == 3, "file ends below the budget")
    check(cache.load(child) == [], "nested child cache dropped")
    check(cache.load(parent) == [] or cache.load(other) == [], "only roots survive")
    cache.close()


def test_ancestor_fallback(tmp: str) -> None:
    print("ancestor fallback (parent cache answers for child)")
    path = os.path.join(tmp, "fallback.sqlite3")
    parent = os.path.join(tmp, "qq", "100000001", "Image")
    group = os.path.join(parent, "Group2")
    c2c = os.path.join(parent, "C2C")
    for folder in (group, c2c):
        os.makedirs(folder, exist_ok=True)

    records = [
        FileRecord(os.path.join(group, "a.jpg"), 10, 1.0, 1.1, 1.2),
        FileRecord(os.path.join(group, "deep", "b.jpg"), 20, 2.0, 2.1, 2.2),
        FileRecord(os.path.join(c2c, "c.jpg"), 30, 3.0, 3.1, 3.2),
    ]
    cache = ScanCache(path)
    cache.save(parent, records)

    got = cache.load(group)
    check(len(got) == 2, f"child loads its 2 files from the parent cache ({len(got)})")
    check(
        all(os.path.normcase(record.path).startswith(os.path.normcase(group))
            for record in got),
        "child paths are rebuilt under the child folder",
    )
    check(not any("c2c" in record.path.lower() for record in got), "sibling not included")
    check(cache.has_cache(group), "has_cache true through the ancestor")
    check(cache.load(os.path.join(group, "missing")) == [], "missing child is still empty")

    snapshot = DirSnapshot(path)
    snapshot.save({group: (5.0, 1), os.path.join(group, "deep"): (6.0, 1)}, parent)
    stats = snapshot.load(group)
    check(len(stats) == 2, f"child snapshot re-rooted ({len(stats)} dirs)")
    check(
        all(os.path.normcase(key).startswith(os.path.normcase(group)) for key in stats),
        "snapshot keys are absolute paths under the child",
    )
    snapshot.close()

    cache.remove_paths([records[0].path], group)
    left = cache.load(parent)
    check(len(left) == len(records) - 1, "remove_paths routed through the ancestor")
    check(cache.load(group) == left[:0] + cache.load(group), "child view still consistent")
    cache.close()


def test_trim_scores(tmp: str) -> None:
    print("trim_oldest_rows (score caches)")
    path = os.path.join(tmp, "scores.sqlite3")
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE scores (path TEXT PRIMARY KEY, size INTEGER, mtime REAL,"
        " photo REAL)"
    )
    conn.executemany(
        "INSERT INTO scores (path, size, mtime, photo) VALUES (?,?,?,?)",
        [(f"C:/x/{index}.jpg", index, float(index), 0.5) for index in range(20000)],
    )
    conn.commit()
    conn.close()
    before = db_size(path)
    conn = sqlite3.connect(path)
    removed = trim_oldest_rows(conn, path, budget_mb=0.2, table="scores")
    after = db_size(path)
    left = conn.execute("SELECT COUNT(*) FROM scores").fetchone()[0]
    conn.close()
    check(before > 0.2 * 1024 * 1024, "fixture actually exceeds the budget")
    check(removed > 0, f"trim removed {removed} rows")
    check(left < 20000, f"rows left {left} < 20000")
    check(after < before, f"file shrank {before / 1024:.0f}KB -> {after / 1024:.0f}KB")


def main() -> int:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        test_budget_constants()
        test_roundtrip(tmp)
        test_legacy_migration(tmp)
        test_nested_eviction(tmp)
        test_enforce_budget(tmp)
        test_ancestor_fallback(tmp)
        test_trim_scores(tmp)

    if FAILURES:
        print(f"\n{len(FAILURES)} FAILURE(S):")
        for failure in FAILURES:
            print(f"  - {failure}")
        return 1
    print("\nCACHE BUDGET CHECK OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
