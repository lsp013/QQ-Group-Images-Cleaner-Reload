"""Time cache materialization and incremental index construction only.

This read-only benchmark never scans the QQ folder or writes to the cache.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import time
from pathlib import Path

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from lib.core import TIME_POLICY_EARLIEST, aggregate_records  # noqa: E402
from lib.incscan import DirSnapshot, IncrementalScan  # noqa: E402
from lib.scan_cache import DEFAULT_SCAN_CACHE_PATH, ScanCache  # noqa: E402

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("root", help="folder represented by the cache")
parser.add_argument("--cache", default=str(DEFAULT_SCAN_CACHE_PATH), help="existing cache database")
args = parser.parse_args()
if not Path(args.cache).is_file():
    raise SystemExit(f"cache database does not exist: {args.cache}")
connection_uri = Path(args.cache).resolve().as_uri() + "?mode=ro"
with sqlite3.connect(connection_uri, uri=True) as connection:
    integrity = connection.execute("PRAGMA quick_check").fetchone()
if not integrity or integrity[0] != "ok":
    raise SystemExit(f"cache database failed quick_check: {integrity!r}")

class ReadOnlyScanCache(ScanCache):
    """Use SQLite read-only URI mode; fail instead of initializing/migrating."""

    def _connection(self):
        if self._conn is None:
            self._conn = sqlite3.connect(connection_uri, uri=True, check_same_thread=False)
        return self._conn


class ReadOnlyDirSnapshot(DirSnapshot):
    """Read existing snapshot rows without creating/upgrading tables."""

    def _connection(self):
        if self._conn is None:
            self._conn = sqlite3.connect(connection_uri, uri=True, check_same_thread=False)
        return self._conn


cache = ReadOnlyScanCache(args.cache)
snapshot = ReadOnlyDirSnapshot(args.cache)
try:
    started = time.perf_counter()
    records = cache.load(args.root)
    file_load = time.perf_counter() - started
    started = time.perf_counter()
    directories = snapshot.load(args.root)
    directory_load = time.perf_counter() - started
    if not records or not directories:
        raise SystemExit("no complete cache for this root; cache was not modified")
    started = time.perf_counter()
    scanner = IncrementalScan(args.root, records, directories)
    index_build = time.perf_counter() - started
    print(f"cache: {args.cache}")
    print(f"root: {args.root}")
    print(f"records: {len(records):,}; directories: {len(directories):,}")
    print(f"file cache materialization: {file_load:.3f}s")
    print(f"directory snapshot materialization: {directory_load:.3f}s")
    print(f"incremental indexes: {index_build:.3f}s")
    started = time.perf_counter()
    groups = aggregate_records(records, TIME_POLICY_EARLIEST)
    group_build = time.perf_counter() - started
    print(f"month aggregation: {group_build:.3f}s ({len(groups):,} groups)")
finally:
    cache.close()
    snapshot.close()
