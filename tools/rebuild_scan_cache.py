"""Rebuild scan_cache.sqlite3 including the per-directory mtime snapshot."""

import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from lib.core import default_scan_folder, scan_files  # noqa: E402
from lib.incscan import DirSnapshot  # noqa: E402
from lib.scan_cache import DEFAULT_SCAN_CACHE_PATH, ScanCache  # noqa: E402

root = sys.argv[1] if len(sys.argv) > 1 else default_scan_folder()
if not root:
    raise SystemExit("usage: rebuild_scan_cache.py <...\\Tencent Files\\<QQ>\\Image>")
print(f"root: {root}")

t0 = time.perf_counter()
stats: dict = {}
records = scan_files(root, None, None, dir_stats=stats)
scan_time = time.perf_counter() - t0
print(f"scan: {len(records):,} files / {len(stats):,} dirs in {scan_time:.1f}s")

t0 = time.perf_counter()
cache = ScanCache(DEFAULT_SCAN_CACHE_PATH)
cache.save(root, records)
cache.close()
print(f"cache save: {time.perf_counter() - t0:.1f}s")

t0 = time.perf_counter()
snapshot = DirSnapshot(DEFAULT_SCAN_CACHE_PATH)
snapshot.save(stats, root)
snapshot.close()
print(f"dir snapshot save: {time.perf_counter() - t0:.1f}s")

size = os.path.getsize(DEFAULT_SCAN_CACHE_PATH) / 1024 / 1024
print(f"cache file: {size:.0f} MB")
print("REBUILD OK")
