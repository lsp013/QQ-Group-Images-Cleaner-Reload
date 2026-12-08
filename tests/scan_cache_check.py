"""Verify the scan cache: save, replay, age, per-path removal, clear."""
import os
import sys
import tempfile
import time
from pathlib import Path

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from lib.core import FileRecord  # noqa: E402
from lib.scan_cache import ScanCache, describe_age  # noqa: E402

failures = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"PASS {name}")
    else:
        failures.append(name)
        print(f"FAIL {name} {detail}")


tmpdir = tempfile.mkdtemp(prefix="scan_cache_test_")
db_path = Path(tmpdir) / "scan_cache.sqlite3"
cache = ScanCache(db_path)
# Real directories: a cache for a folder that no longer exists is pruned on save.
root = os.path.join(tmpdir, "QQfiles", "100000001", "Image")
os.makedirs(root, exist_ok=True)

records = [
    FileRecord(rf"{root}\Group2\aa\a1_tmb.jpg", 1024, 1.0, 2.0, 3.0),
    FileRecord(rf"{root}\Group2\aa\a2_tmb.jpg", 2048, 4.0, 5.0, 6.0),
    FileRecord(rf"{root}\Group2\bb\b1.jpg", 4096, 7.0, 8.0, 9.0),
]

check("empty cache has nothing", cache.load(root) == [])
check("no timestamp before save", cache.scanned_at(root) is None)

started = time.perf_counter()
cache.save(root, records)
save_ms = (time.perf_counter() - started) * 1000
check("save fast", save_ms < 500, f"{save_ms:.1f} ms")

loaded = cache.load(root)
check("round trip count", len(loaded) == 3, str(len(loaded)))
check(
    "fields preserved",
    loaded[0] == records[0],
    f"{loaded[0]} != {records[0]}",
)
check("has_cache true", cache.has_cache(root))
age = cache.age_seconds(root)
check("age is small", age is not None and age < 5, repr(age))

# A second save replaces, never appends.
cache.save(root, records[:2])
check("save replaces", len(cache.load(root)) == 2, str(len(cache.load(root))))

# Per-path removal (used after delete/move).
cache.save(root, records)
cache.remove_paths([records[1].path])
remaining = cache.load(root)
check("remove_paths drops one", len(remaining) == 2, str(len(remaining)))
check(
    "remove_paths keeps others",
    all(record.path != records[1].path for record in remaining),
)

# A different root is independent.
other = os.path.join(tmpdir, "somewhere", "else")
os.makedirs(other, exist_ok=True)
cache.save(other, [FileRecord(rf"{other}\x.jpg", 1, 1.0, 1.0, 1.0)])
check("two roots coexist", len(cache.load(other)) == 1 and len(cache.load(root)) == 2)

cache.clear(root)
check("clear empties one root", cache.load(root) == [] and len(cache.load(other)) == 1)

# Persistence across instances.
cache.close()
reopened = ScanCache(db_path)
check("persists across instances", len(reopened.load(other)) == 1)
reopened.close()

# Age formatting.
check("age just now", describe_age(30) == "刚刚", describe_age(30))
check("age minutes", describe_age(300) == "5 分钟前", describe_age(300))
check("age hours", describe_age(7200) == "2 小时前", describe_age(7200))
check("age days", describe_age(86400 * 3) == "3 天前", describe_age(86400 * 3))
check("age english", describe_age(7200, "en") == "2 h ago", describe_age(7200, "en"))
check("age none", describe_age(None) == "")

import shutil

shutil.rmtree(tmpdir, ignore_errors=True)

print()
if failures:
    print(f"SCAN CACHE TESTS FAILED: {failures}")
    sys.exit(1)
print("SCAN CACHE TESTS OK")
