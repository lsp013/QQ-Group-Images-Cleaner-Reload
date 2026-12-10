"""Benchmark scan, cache loading, incremental validation, and persistence phases."""

import argparse
import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from lib.core import default_scan_folder, scan_files  # noqa: E402
from lib.incscan import DirSnapshot, IncrementalScan  # noqa: E402
from lib.scan_cache import DEFAULT_SCAN_CACHE_PATH, ScanCache  # noqa: E402

parser = argparse.ArgumentParser(description="Benchmark a full scan and cache phases.")
parser.add_argument("root", nargs="?", default=default_scan_folder())
parser.add_argument("--cache", default=None, help="cache database path (defaults to the application's scan cache)")
parser.add_argument("--repeat", type=int, default=1, help="number of unchanged incremental passes before rebuild")
args = parser.parse_args()
root = args.root
cache_path = args.cache or DEFAULT_SCAN_CACHE_PATH
if not root:
    raise SystemExit("usage: rebuild_scan_cache.py <image-root> [--cache TEMP.sqlite3]")
print(f"root: {root}")
print(f"cache: {cache_path}")

total_started = time.perf_counter()
t0 = time.perf_counter()
stats: dict = {}
records = scan_files(root, None, None, dir_stats=stats)
scan_time = time.perf_counter() - t0
print(f"full scan: {len(records):,} files / {len(stats):,} dirs in {scan_time:.1f}s")

cache = ScanCache(cache_path)
snapshot = DirSnapshot(cache_path)
try:
    t0 = time.perf_counter()
    loaded = cache.load(root)
    cache_load_time = time.perf_counter() - t0
    print(f"cache load/materialize: {len(loaded):,} files in {cache_load_time:.1f}s")

    t0 = time.perf_counter()
    known = snapshot.load(root)
    snapshot_load_time = time.perf_counter() - t0
    print(f"snapshot load/materialize: {len(known):,} dirs in {snapshot_load_time:.1f}s")

    if loaded and known:
        t0 = time.perf_counter()
        incremental = IncrementalScan(root, loaded, known)
        index_time = time.perf_counter() - t0
        print(f"incremental indexes: {index_time:.1f}s")
        for run in range(max(args.repeat, 1)):
            t0 = time.perf_counter()
            incremental_records = incremental.run()
            walk_time = time.perf_counter() - t0
            print(
                f"unchanged incremental {run + 1}: {len(incremental_records):,} files in {walk_time:.1f}s; "
                f"reused dirs={incremental.reused_dirs:,}, files={incremental.reused_files:,}"
            )
            del incremental_records
    else:
        print("cache comparison: no complete prior cache; unchanged-incremental phase skipped")

    t0 = time.perf_counter()
    cache.save(root, records)
    cache_save_time = time.perf_counter() - t0
    print(f"file cache save: {cache_save_time:.1f}s")

    t0 = time.perf_counter()
    snapshot.save(stats, root)
    snapshot_save_time = time.perf_counter() - t0
    print(f"directory snapshot save: {snapshot_save_time:.1f}s")
finally:
    snapshot.close()
    cache.close()

print(f"end-to-end: {time.perf_counter() - total_started:.1f}s")
print(f"cache file: {os.path.getsize(cache_path) / 1024 / 1024:.0f} MB")
print("REBUILD OK")
