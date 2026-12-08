"""Run the scan-cache migration and report the before/after footprint."""

import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from lib.cache_budget import BUDGET_MB, db_size, describe_mb  # noqa: E402
from lib.core import default_scan_folder  # noqa: E402
from lib.incscan import DirSnapshot  # noqa: E402
from lib.scan_cache import DEFAULT_SCAN_CACHE_PATH, ScanCache  # noqa: E402

ROOT = sys.argv[1] if len(sys.argv) > 1 else default_scan_folder()
if not ROOT:
    raise SystemExit("usage: migrate_cache.py <...\\Tencent Files\\<QQ>\\Image>")

before = db_size(DEFAULT_SCAN_CACHE_PATH)
print(f"before        : {describe_mb(before)}")

t0 = time.perf_counter()
cache = ScanCache(DEFAULT_SCAN_CACHE_PATH)
records = cache.load(ROOT)
print(f"load          : {time.perf_counter() - t0:5.1f}s  ({len(records):,} records)")
print(f"after files   : {describe_mb(db_size(DEFAULT_SCAN_CACHE_PATH))}")

t0 = time.perf_counter()
snapshot = DirSnapshot(DEFAULT_SCAN_CACHE_PATH)
known = snapshot.load(ROOT)
print(f"dirs load     : {time.perf_counter() - t0:5.1f}s  ({len(known):,} dirs)")
print(f"after dirs    : {describe_mb(db_size(DEFAULT_SCAN_CACHE_PATH))}")

cache.prune_missing_roots()
print(f"after prune   : {describe_mb(db_size(DEFAULT_SCAN_CACHE_PATH))}")

t0 = time.perf_counter()
evicted = cache.enforce_budget()
print(
    f"budget {BUDGET_MB['scan_cache']} MB: evicted {evicted} root(s)"
    f" in {time.perf_counter() - t0:5.1f}s"
)
print(f"final         : {describe_mb(db_size(DEFAULT_SCAN_CACHE_PATH))}")

conn = cache._connection()
for row in conn.execute(
    "SELECT root, file_count, scanned_at FROM meta ORDER BY file_count DESC"
):
    print(f"  {row[1]:>7} files  {row[0]}")
print("  dirs rows:", conn.execute("SELECT COUNT(*) FROM dirs").fetchone()[0])
snapshot.close()
cache.close()
print("MIGRATION CHECK OK")
