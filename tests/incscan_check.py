"""Incremental rescan: correctness on a temp tree + one real run."""

import os
import shutil
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from lib.core import ScanCanceled, scan_files  # noqa: E402
from lib.incscan import DirSnapshot, IncrementalScan, collect_dir_stats  # noqa: E402
from lib.scan_cache import ScanCache  # noqa: E402

failures = []


def check(condition, message):
    if condition:
        print(f"  ok   {message}")
    else:
        print(f"  FAIL {message}")
        failures.append(message)


def touch(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def make_tree(root):
    for shard in ("aa", "bb", "cc"):
        for sub in ("11", "22"):
            for index in range(3):
                touch(os.path.join(root, shard, sub, f"img{index}.jpg"))
    touch(os.path.join(root, "top.jpg"))
    # quarantine folders must never be scanned
    touch(os.path.join(root, "_NSFW", "moved.jpg"))
    touch(os.path.join(root, "_REVIEW", "moved.jpg"))


def scan_with(root, cache, snapshot_db, incremental):
    cached = cache.load(root)
    known = snapshot_db.load()
    if not incremental or not cached or not known:
        stats = {}
        records = scan_files(root, dir_stats=stats)
        cache.save(root, records)
        snapshot_db.save(stats, root)
        return records, None
    scanner = IncrementalScan(root, cached, known)
    records = scanner.run()
    cache.save(root, records)
    snapshot_db.save(scanner.stats, root)
    return records, scanner


def paths(records):
    return sorted(os.path.normcase(r.path) for r in records)


temp = tempfile.mkdtemp(prefix="incscan_")
root = os.path.join(temp, "Image")
cache_path = os.path.join(temp, "cache.sqlite3")
make_tree(root)
# NTFS commits a directory's mtime a few ms after the last write; without this
# pause the very first comparison sees a "newer" directory and rescans it.
time.sleep(0.2)

cache = ScanCache(cache_path)
snap = DirSnapshot(cache_path)

try:
    print("first (full) scan")
    first, _ = scan_with(root, cache, snap, incremental=True)
    check(len(first) == 3 * 2 * 3 + 1, f"full scan found {len(first)} files (expect 19)")

    print("second scan, nothing changed")
    t0 = time.perf_counter()
    second, scanner = scan_with(root, cache, snap, incremental=True)
    elapsed = time.perf_counter() - t0
    check(paths(first) == paths(second), "same file list")
    check(scanner is not None and scanner.scanned_dirs == 0, f"no directory rescanned ({scanner.scanned_dirs})")
    check(scanner.reused_dirs >= 7, f"reused {scanner.reused_dirs} directories")
    check(scanner.scanned_files == 0, "no file stat'ed")
    print(f"  ({elapsed * 1000:.0f} ms)")

    print("new file in an existing directory")
    touch(os.path.join(root, "bb", "22", "new.jpg"))
    third, scanner = scan_with(root, cache, snap, incremental=True)
    check(len(third) == len(first) + 1, f"picked up the new file ({len(third)})")
    check(scanner.scanned_dirs == 1, f"only one directory rescanned ({scanner.scanned_dirs})")

    print("new subdirectory")
    touch(os.path.join(root, "cc", "33", "deep.jpg"))
    fourth, scanner = scan_with(root, cache, snap, incremental=True)
    check(len(fourth) == len(third) + 1, f"picked up the new subtree ({len(fourth)})")
    check(scanner.scanned_dirs >= 1, "the new directory was scanned")

    print("deleted file")
    os.remove(os.path.join(root, "aa", "11", "img0.jpg"))
    fifth, scanner = scan_with(root, cache, snap, incremental=True)
    check(len(fifth) == len(fourth) - 1, f"picked up the deletion ({len(fifth)})")

    print("unchanged again after the edits")
    sixth, scanner = scan_with(root, cache, snap, incremental=True)
    check(paths(fifth) == paths(sixth), "stable file list")
    check(scanner.scanned_dirs == 0, "back to zero rescans")

    print("quarantine folders")
    check(
        all("_NSFW" not in r.path and "_REVIEW" not in r.path for r in sixth),
        "_NSFW / _REVIEW never scanned",
    )

    print("cancel token")
    cancelled = False
    try:
        IncrementalScan(root, cache.load(root), snap.load(), None, lambda: True).run()
    except ScanCanceled:
        cancelled = True
    check(cancelled, "ScanCanceled raised")

    print("snapshot survives a reopen")
    snap.close()
    reopened = DirSnapshot(cache_path)
    check(len(reopened.load()) >= 7, f"snapshot reloaded ({len(reopened.load())} dirs)")
    reopened.close()

    print("cached descendant query")
    child = os.path.join(root, "AA", "11")
    cached_child = cache.load(child)
    live_child = scan_files(child)
    check(paths(cached_child) == paths(live_child), "subtree file-cache query matches a fresh child scan")
    child_snapshot = snap.load(child)
    child_prefix = os.path.normcase(os.path.normpath(child)) + os.sep
    check(
        bool(child_snapshot)
        and all(
            path == os.path.normcase(os.path.normpath(child)) or path.startswith(child_prefix)
            for path in child_snapshot
        ),
        "subtree directory snapshot is re-rooted",
    )
finally:
    cache.close()
    shutil.rmtree(temp, ignore_errors=True)

print("INCREMENTAL SCAN CHECK OK" if not failures else f"FAILURES: {failures}")
sys.exit(0 if not failures else 1)
