"""Drop cache rows whose root folder no longer exists."""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from lib.scan_cache import DEFAULT_SCAN_CACHE_PATH, ScanCache  # noqa: E402

cache = ScanCache(DEFAULT_SCAN_CACHE_PATH)
conn = cache._connection()
roots = [row[0] for row in conn.execute("SELECT root FROM meta").fetchall()]
for root in roots:
    if not os.path.isdir(root):
        cache.clear(root)
        print(f"dropped: {root}")
print("kept:", [row[0] for row in conn.execute("SELECT root FROM meta")])
for root, stamp, count in conn.execute(
    "SELECT root, scanned_at, file_count FROM meta"
):
    print(f"  {count:>7} files  scanned_at={stamp:.0f}")
print(f"db size: {os.path.getsize(DEFAULT_SCAN_CACHE_PATH) / 1e6:.1f} MB")
cache.close()
